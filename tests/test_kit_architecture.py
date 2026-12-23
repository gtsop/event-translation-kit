"""Unit and integration tests for hardware drivers, idempotency, UFW checks, and docs links."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from hallspeak_kit.checks import _summarize_role, collect_all_checks, format_checks_report
from hallspeak_kit.common import (
    bundle_is_synced,
    bundle_root,
    get_env_kv,
    read_env_file,
    set_env_kv,
    sync_app_bundle,
    ufw_rules_match_spec,
    update_env_file,
    write_if_changed,
)
from hallspeak_kit.laptop_host import _render_kit_env
from hardware.base import (
    CheckItem,
    LaptopDriver,
    RouterDriver,
    SwitchDriver,
    WapDriver,
    prompt_new_secret,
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


def test_env_kv_and_sync_app_bundle_idempotent(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nPUBLIC_ADDRESS=127.0.0.1\n", encoding="utf-8")
    assert get_env_kv(env_file, "PUBLIC_ADDRESS") == "127.0.0.1"

    assert set_env_kv(env_file, "PUBLIC_ADDRESS", "10.10.10.10") is True
    assert set_env_kv(env_file, "PUBLIC_ADDRESS", "10.10.10.10") is False
    assert update_env_file(env_file, {"MEDIA_MAX_WORKERS": "1", "PUID": "1000"}) is True
    assert update_env_file(env_file, {"MEDIA_MAX_WORKERS": "1", "PUID": "1000"}) is False
    parsed = read_env_file(env_file)
    assert parsed["PUBLIC_ADDRESS"] == "10.10.10.10"
    assert parsed["MEDIA_MAX_WORKERS"] == "1"
    assert parsed["PUID"] == "1000"

    fake_opt = tmp_path / "opt_hallspeak"
    (fake_opt / "scripts").mkdir(parents=True)
    (fake_opt / "scripts" / "obsolete-legacy.sh").write_text("stale", encoding="utf-8")
    (fake_opt / "desktop").mkdir(parents=True)
    (fake_opt / "desktop" / "stale.desktop").write_text("stale", encoding="utf-8")

    sync_app_bundle(fake_opt, bundle_root())
    assert bundle_is_synced(fake_opt, bundle_root()) is True
    assert not (fake_opt / "scripts" / "obsolete-legacy.sh").exists()
    assert not (fake_opt / "desktop" / "stale.desktop").exists()
    assert (fake_opt / "hallspeak_kit" / "checks.py").is_file()
    assert (fake_opt / "hardware" / "base.py").is_file()
    assert os.access(fake_opt / "scripts" / "kit.py", os.X_OK)
    assert os.access(fake_opt / "hardware" / "router" / "ar750" / "ops.sh", os.X_OK)

    # Simulate git pull modifying a file in the repo vs installed /opt/hallspeak
    (fake_opt / "scripts" / "config" / "Caddyfile.kit").write_text("outdated\n", encoding="utf-8")
    assert bundle_is_synced(fake_opt, bundle_root()) is False
    sync_app_bundle(fake_opt, bundle_root())
    assert bundle_is_synced(fake_opt, bundle_root()) is True

    # Self-sync (running directly from /opt/hallspeak) must succeed without deleting itself
    sync_app_bundle(fake_opt, fake_opt)
    assert (fake_opt / "scripts" / "kit.py").is_file()


def test_render_kit_env_and_laptop_check_agreement(tmp_path: Path) -> None:
    from hallspeak_kit.checks import check_laptop_role

    conf_dir = bundle_root() / "scripts" / "config"
    existing = {"HALLSPEAK_VERSION": "0.17.0", "MEDIA_RTC_PORT_BASE": "44410"}
    rendered = _render_kit_env(
        conf_dir,
        existing,
        hallspeak_ip="10.10.10.10",
        max_workers="4",
        rtc_base="44410",
        uid=1000,
        gid=1000,
    )
    assert write_if_changed(tmp_path / ".env", rendered) is True
    assert write_if_changed(tmp_path / ".env", rendered) is False
    write_if_changed(tmp_path / "Caddyfile", (conf_dir / "Caddyfile.kit").read_text(encoding="utf-8"))
    write_if_changed(tmp_path / "compose.yaml", (conf_dir / "compose.yaml").read_text(encoding="utf-8"))

    parsed = read_env_file(tmp_path / ".env")
    assert parsed["HALLSPEAK_VERSION"] == "0.17.0"
    assert parsed["MEDIA_RTC_PORT_BASE"] == "44410"
    assert parsed["MEDIA_MAX_WORKERS"] == "4"
    assert parsed["PUBLIC_ADDRESS"] == "10.10.10.10"

    reg = HardwareRegistry(state_file=tmp_path / "hardware.conf")
    items = check_laptop_role(reg.get_laptop_driver("x201"), app_dir=tmp_path)
    cfg_check = next(c for c in items if c.name == "Hallspeak config")
    assert cfg_check.status == "OK"

    for cf_name in ("Caddyfile.base", "Caddyfile.kit"):
        cf_txt = (conf_dir / cf_name).read_text(encoding="utf-8")
        assert "default_sni 10.10.10.10" in cf_txt
        assert "protocols h1 h2" in cf_txt

    # Old Caddyfile lacking default_sni must be flagged fixable so kit.py updates it
    write_if_changed(tmp_path / "Caddyfile", "https://10.10.10.10 {\n\ttls internal\n}\n")
    items_stale = check_laptop_role(reg.get_laptop_driver("x201"), app_dir=tmp_path)
    stale_cfg = next(c for c in items_stale if c.name == "Hallspeak config")
    assert stale_cfg.status == "FAIL"
    assert stale_cfg.fixable is True


def test_ufw_rules_match_spec_validation() -> None:
    good_ufw = """Status: active
Logging: on (low)
Default: deny (incoming), allow (outgoing), disabled (routed)
New profiles: skip

To                         Action      From
--                         ------      ----
80/tcp                     ALLOW IN    Anywhere                   # hallspeak-http
443/tcp                    ALLOW IN    Anywhere                   # hallspeak-https
44400:44401/tcp            ALLOW IN    Anywhere                   # hallspeak-rtc-tcp
44400:44401/udp            ALLOW IN    Anywhere                   # hallspeak-rtc-udp
80/tcp (v6)                ALLOW IN    Anywhere (v6)              # hallspeak-http
"""
    assert ufw_rules_match_spec(good_ufw, "44400", "44401", allow_ssh=False) is True
    assert ufw_rules_match_spec(good_ufw, "44400", "44401", allow_ssh=None) is True
    assert ufw_rules_match_spec(good_ufw, "44400", "44401", allow_ssh=True) is False
    assert ufw_rules_match_spec(good_ufw, "44400", "44403", allow_ssh=False) is False

    stray_rule = good_ufw + "Anywhere                   ALLOW IN    192.168.1.0/24\n"
    assert ufw_rules_match_spec(stray_rule, "44400", "44401", allow_ssh=False) is False


def test_non_interactive_secret_prompt_rejects_short_keep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert (
        prompt_new_secret(
            "WAP admin password",
            keep_value="ValidKeep12",
            allow_keep=True,
            min_len=8,
            max_len=32,
        )
        == "ValidKeep12"
    )
    with pytest.raises(RuntimeError):
        prompt_new_secret(
            "WAP admin password",
            keep_value="short6",
            allow_keep=True,
            min_len=8,
            max_len=32,
        )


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


def test_no_em_dashes_in_tracked_files() -> None:
    root = bundle_root()
    tracked = subprocess.run(
        ["git", "ls-files"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    offenders = [
        rel
        for rel in tracked
        if (root / rel).is_file()
        and "\u2014" in (root / rel).read_text(encoding="utf-8", errors="ignore")
    ]
    assert not offenders, f"Tracked files contain U+2014 em dashes: {offenders}"


def test_mkdocs_build_has_zero_broken_links(tmp_path: Path) -> None:
    site_dir = tmp_path / "site"
    res = subprocess.run(
        [sys.executable, "-m", "mkdocs", "build", "--strict", "-d", str(site_dir)],
        cwd=str(bundle_root()),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"mkdocs build --strict failed:\n{res.stderr}"

    assert (site_dir / "setup" / "01-laptop.html").is_file()
    assert (site_dir / "setup" / "02-router.html").is_file()
    assert (site_dir / "setup" / "03-wap.html").is_file()
    assert (site_dir / "setup" / "04-switch-and-labels.html").is_file()
    assert (site_dir / "setup" / "05-bench-test-and-expansion.html").is_file()
    assert (site_dir / "operation" / "quick-card.html").is_file()

    for html_file in site_dir.rglob("*.html"):
        if html_file.name == "404.html":
            continue
        txt = html_file.read_text(encoding="utf-8")
        for href in re.findall(r'href="([^"]+)"', txt):
            if href.startswith(("http://", "https://", "#", "mailto:", "javascript:")):
                continue
            clean = href.split("#", 1)[0].split("?", 1)[0]
            target = html_file if not clean else (html_file.parent / clean).resolve()
            assert target.is_file(), f"Broken link in {html_file.relative_to(site_dir)}: {href!r} -> {target}"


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
