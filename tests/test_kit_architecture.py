"""Unit and integration tests for the Python hardware driver classes and kit core."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from hallspeak_kit.checks import _summarize_role, collect_all_checks, format_checks_report
from hallspeak_kit.common import (
    bundle_root,
    get_env_kv,
    read_env_file,
    set_env_kv,
    sync_app_bundle,
    write_if_changed,
)
from hardware.base import (
    CheckItem,
    LaptopDriver,
    RouterDriver,
    SwitchDriver,
    WapDriver,
)
from hardware.registry import HardwareRegistry, HardwareSelection


def test_builtin_drivers_discovered_and_typed(tmp_path: Path) -> None:
    state_file = tmp_path / "hardware.conf"
    reg = HardwareRegistry(state_file=state_file)

    assert reg.driver_exists("laptop", "x201")
    assert reg.driver_exists("router", "ar750")
    assert reg.driver_exists("wap", "wa1201")
    assert reg.driver_exists("switch", "gs305v3")

    laptop = reg.get_laptop_driver("x201")
    router = reg.get_router_driver("ar750")
    wap = reg.get_wap_driver("wa1201")
    switch = reg.get_switch_driver("gs305v3")

    assert isinstance(laptop, LaptopDriver)
    assert isinstance(router, RouterDriver)
    assert isinstance(wap, WapDriver)
    assert isinstance(switch, SwitchDriver)

    assert laptop.driver_name == "Lenovo ThinkPad X201"
    assert router.factory_ip == "192.168.8.1"
    assert wap.factory_ip == "192.168.0.254"
    assert switch.ports == 5


def test_abstract_interface_enforced() -> None:
    class IncompleteRouter(RouterDriver):
        driver_id = "bad"
        driver_name = "Incomplete Router"
        factory_ip = "192.168.1.1"
        factory_setup_cidr = "192.168.1.100/24"

        def check(self) -> list[CheckItem]:
            return []

    with pytest.raises(TypeError):
        IncompleteRouter()  # type: ignore[abstract]


def test_pluggable_new_hardware_driver_with_bash_helper(tmp_path: Path) -> None:
    hw_root = tmp_path / "hardware"
    rtr_dir = hw_root / "router" / "mockrtr"
    rtr_dir.mkdir(parents=True)

    (rtr_dir / "ops.sh").write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\nprintf 'configured:%s\\n' \"$1\"\n",
        encoding="utf-8",
    )
    (rtr_dir / "driver.py").write_text(
        """from hardware.base import CheckItem, RouterDriver

class MockRouterDriver(RouterDriver):
    driver_id = "mockrtr"
    driver_name = "Mock Travel Router"
    factory_ip = "192.168.99.1"
    factory_setup_cidr = "192.168.99.100/24"
    configured_target = ""

    def check(self):
        return [CheckItem("OK", "Mock check", "Healthy", False)]

    def configure(self, *, reset=False, skip_update=False, firmware_path=None, target_ip=None):
        res = self.run_bash_helper("ops.sh", [target_ip or "10.10.10.1"], capture_output=True)
        MockRouterDriver.configured_target = res.stdout.strip()
""",
        encoding="utf-8",
    )

    state_file = tmp_path / "hardware.conf"
    reg = HardwareRegistry(hardware_root=hw_root, state_file=state_file)
    assert reg.list_drivers("router") == [{"id": "mockrtr", "name": "Mock Travel Router"}]

    drv = reg.get_router_driver("mockrtr")
    assert drv.check() == [CheckItem("OK", "Mock check", "Healthy", False)]
    drv.configure(target_ip="10.10.10.1")
    assert getattr(drv.__class__, "configured_target") == "configured:10.10.10.1"


def test_registry_state_persistence_and_switch_label_reset(tmp_path: Path) -> None:
    state_file = tmp_path / "hardware.conf"
    reg = HardwareRegistry(state_file=state_file)

    reg.set_state("SWITCH_MODEL", "gs305v3", require_root=False)
    reg.set_state("SWITCH_LABELS_CONFIRMED", "1", require_root=False)
    assert reg.get_state("SWITCH_LABELS_CONFIRMED") == "1"

    reg.save_selection(
        HardwareSelection(laptop="x201", router="ar750", wap="wa1201", switch="other_sw"),
        require_root=False,
    )
    assert reg.get_state("SWITCH_LABELS_CONFIRMED") == "0"


def test_write_if_changed_preserves_inode_and_idempotency(tmp_path: Path) -> None:
    target = tmp_path / "Caddyfile"
    assert write_if_changed(target, "first\n") is True
    inode_before = target.stat().st_ino

    assert write_if_changed(target, "first\n") is False
    assert target.stat().st_ino == inode_before

    assert write_if_changed(target, "second\n") is True
    assert target.stat().st_ino == inode_before
    assert target.read_text(encoding="utf-8") == "second\n"


def test_env_kv_and_sync_app_bundle(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nPUBLIC_ADDRESS=127.0.0.1\n", encoding="utf-8")
    assert get_env_kv(env_file, "PUBLIC_ADDRESS") == "127.0.0.1"

    assert set_env_kv(env_file, "PUBLIC_ADDRESS", "10.10.10.10") is True
    assert set_env_kv(env_file, "MEDIA_MAX_WORKERS", "1") is True
    parsed = read_env_file(env_file)
    assert parsed["PUBLIC_ADDRESS"] == "10.10.10.10"
    assert parsed["MEDIA_MAX_WORKERS"] == "1"

    fake_opt = tmp_path / "opt_hallspeak"
    sync_app_bundle(fake_opt, bundle_root())
    assert (fake_opt / "hallspeak_kit" / "checks.py").is_file()
    assert (fake_opt / "hardware" / "base.py").is_file()
    assert os.access(fake_opt / "scripts" / "kit.py", os.X_OK)
    assert os.access(fake_opt / "hardware" / "router" / "ar750" / "ops.sh", os.X_OK)


def test_role_summarization_and_live_checks(tmp_path: Path) -> None:
    ready_summary = _summarize_role(
        "switch",
        "gs305v3",
        "Netgear GS305v3",
        [CheckItem("OK", "Port & power labels", "Verified", False)],
        [{"id": "gs305v3", "name": "Netgear GS305v3"}],
    )
    assert ready_summary["state"] == "READY"
    assert ready_summary["fixable"] is False

    fix_summary = _summarize_role(
        "router",
        "ar750",
        "GL.iNet GL-AR750",
        [CheckItem("FAIL", "Offline DNS", "No reply", True)],
        [{"id": "ar750", "name": "GL.iNet GL-AR750"}],
    )
    assert fix_summary["state"] == "NEEDS_FIX"
    assert fix_summary["fixable"] is True

    reg = HardwareRegistry(state_file=tmp_path / "hardware.conf")
    data = collect_all_checks(reg, app_dir=tmp_path / "missing_opt")
    assert len(data["roles"]) == 4
    report, any_fail = format_checks_report(data, use_color=False)
    assert "Laptop" in report and "Router" in report and "WAP" in report and "Switch" in report
    assert any_fail is True


@pytest.mark.parametrize(
    "script_name",
    [
        "kit.py",
        "install.py",
        "harden.py",
        "configure-router.py",
        "configure-wap.py",
        "configure-switch.py",
        "setup-lan-ip.py",
        "enable-wifi-debug.py",
        "debug-crash.py",
        "wipe-event-data.py",
        "open-admin.py",
        "guest-qr.py",
    ],
)
def test_cli_entrypoints_help_and_unknown_flag_rejection(script_name: str) -> None:
    script_path = bundle_root() / "scripts" / script_name
    help_res = subprocess.run(
        [sys.executable, str(script_path), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_res.returncode == 0, f"{script_name} --help failed: {help_res.stderr}"

    bad_res = subprocess.run(
        [sys.executable, str(script_path), "--definitely-invalid-flag"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_res.returncode != 0, f"{script_name} accepted an unknown flag"
