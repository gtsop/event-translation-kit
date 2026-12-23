"""Unit and workflow tests for TP-Link TL-WA1201 discovery, crypto, protocol, and guided recovery."""

from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

import hardware.base as hw_base
import hardware.wap.wa1201.driver as wa_drv
from hardware.wap.wa1201.driver import Wa1201WapDriver
from hardware.wap.wa1201.wa1201_api import (
    HttpTransport,
    LuciWapBackend,
    WapAuthError,
    WapError,
    aes128_cbc_decrypt_b64,
    aes128_cbc_encrypt_b64,
    extract_firmware_file,
    inspect_http_banner,
    tddp_security_encode,
    validate_firmware_matches_hardware,
    verify_wap_info,
)


def test_aes128_cbc_roundtrip() -> None:
    key = "1234567890123456"
    iv = "6543210987654321"
    msg = "operation=write&ssid=Hallspeak-Audio&channel=36"
    enc = aes128_cbc_encrypt_b64(msg, key, iv)
    assert aes128_cbc_decrypt_b64(enc, key, iv) == msg


def test_tddp_security_encode_deterministic() -> None:
    tok1 = tddp_security_encode("AdminPass123")
    tok2 = tddp_security_encode("AdminPass123")
    assert tok1 == tok2
    assert len(tok1) == 15
    assert tok1 != tddp_security_encode("DifferentPass123")


def test_extract_firmware_and_hw_validation(tmp_path: Path) -> None:
    zip_path = tmp_path / "TL-WA1201_V2_221011.zip"
    fake_bin_name = "wa1201v2_eu-up-ver1-0-4-P1[20221011-rel54321].bin"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(fake_bin_name, b"\x00" * 600_000)

    out_dir = tmp_path / "extracted"
    out_dir.mkdir()
    extracted = extract_firmware_file(str(zip_path), str(out_dir))
    assert extracted.endswith(fake_bin_name)

    validate_firmware_matches_hardware(extracted, "2")
    with pytest.raises(WapError):
        validate_firmware_matches_hardware(extracted, "3")


def test_verify_wap_info_checks_all_fields() -> None:
    good = {
        "mode": "ap",
        "wifi_2g_enable": "off",
        "wifi_5g_enable": "on",
        "ssid_5g": "Hallspeak-Audio",
        "channel_5g": "36",
        "htmode_5g": "40",
        "wps_enable": "off",
        "portal_enable": "off",
        "dhcp_enable": "off",
        "isolate_5g": "on",
        "lan_ip": "10.10.10.2",
    }
    verify_wap_info(
        good,
        expected_ssid="Hallspeak-Audio",
        expected_channel=36,
        expected_htmode="40",
        expected_isolate=True,
        expected_ip="10.10.10.2",
    )

    bad = dict(good, dhcp_enable="on")
    with pytest.raises(WapError, match="dhcp_enable"):
        verify_wap_info(
            bad,
            expected_ssid="Hallspeak-Audio",
            expected_channel=36,
            expected_htmode="40",
            expected_isolate=True,
            expected_ip="10.10.10.2",
        )


def test_ensure_target_route_avoids_home_wifi_subnet_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hw_base.os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        hw_base,
        "list_all_interface_ipv4",
        lambda: [("wlan0", "192.168.0.100/24"), ("eth0", "10.10.10.10/24")],
    )
    recorded_cmds: List[List[str]] = []

    def fake_run(cmd: List[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        recorded_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(hw_base.subprocess, "run", fake_run)

    bound = hw_base.ensure_target_route("eth0", "192.168.0.254")
    assert bound == "192.168.0.249/32"
    assert ["ip", "addr", "replace", "192.168.0.249/32", "dev", "eth0"] in recorded_cmds
    assert [
        "ip",
        "route",
        "replace",
        "192.168.0.254/32",
        "dev",
        "eth0",
        "src",
        "192.168.0.249",
    ] in recorded_cmds


def test_admin_password_rejects_spaces(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(RuntimeError, match="WAP_PASSWORD"):
        hw_base.prompt_new_secret(
            "WAP admin password",
            preset="Has Space123",
            min_len=8,
            max_len=32,
            ascii_only=True,
            allow_spaces=False,
            env_hint="WAP_PASSWORD",
        )
    ok = hw_base.prompt_new_secret(
        "WAP admin password",
        preset="NoSpaces123!",
        min_len=8,
        max_len=32,
        ascii_only=True,
        allow_spaces=False,
        env_hint="WAP_PASSWORD",
    )
    assert ok == "NoSpaces123!"


def test_inspect_http_banner_distinguishes_tplink_from_router(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_req_tplink(
        self: HttpTransport, method: str, path: str, **_kw: Any
    ) -> Tuple[int, Dict[str, str], bytes]:
        return 200, {"server": "TP-LINK HTTPD"}, b"<html><title>TL-WA1201</title></html>"

    monkeypatch.setattr(HttpTransport, "request", fake_req_tplink)
    b1 = inspect_http_banner("192.168.0.254")
    assert b1["http_open"] is True
    assert b1["is_tplink_ui"] is True
    assert b1["is_other_known"] is False

    def fake_req_glinet(
        self: HttpTransport, method: str, path: str, **_kw: Any
    ) -> Tuple[int, Dict[str, str], bytes]:
        return 200, {"server": "nginx"}, b"<html><title>GL.iNet Admin Panel</title></html>"

    monkeypatch.setattr(HttpTransport, "request", fake_req_glinet)
    b2 = inspect_http_banner("10.10.10.1")
    assert b2["is_other_known"] is True
    assert b2["is_tplink_ui"] is False


def test_luci_dhcps_fallback_matches_current_lan_subnet(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = LuciWapBackend(HttpTransport("10.10.10.143"))
    backend.stok = "tok123"

    dhcp_writes: List[Dict[str, Any]] = []

    def fake_read(path: str) -> Dict[str, Any]:
        if path == "admin/system?form=sysmode":
            return {"mode": "ap"}
        if path == "admin/wireless?form=region":
            return {"capability": {"channel_5g": [36, 40, 44, 48], "hwmode_5g": ["anac_5"]}}
        if path == "admin/wireless?form=wireless_2g":
            return {"enable": "on", "ssid": "TP-Link_2G"}
        if path == "admin/wireless?form=wireless_5g":
            return {"enable": "on", "ssid": "TP-Link_5G", "hwmode": "anac_5"}
        if path == "admin/wireless?form=syspara_5g":
            return {"beacon_int": "100"}
        if path == "admin/network?form=lan_ipv4":
            return {"lan_type": "dynamic", "ipaddr": "10.10.10.143", "mask_type": "255.255.255.0", "lan_gw": "10.10.10.1"}
        if path == "admin/dhcps?form=setting":
            return {"enable": "auto", "ipaddr_start": "192.168.0.100", "ipaddr_end": "192.168.0.199"}
        return {}

    def fake_write(path: str, fields: Dict[str, Any], timeout: float = 15.0) -> Dict[str, Any]:
        if path == "admin/dhcps?form=setting":
            dhcp_writes.append(dict(fields))
            if not str(fields.get("ipaddr_start", "")).startswith("10.10.10."):
                raise WapError("Ip address pool is invalid")
        return {}

    monkeypatch.setattr(backend, "_read_form", fake_read)
    monkeypatch.setattr(backend, "_write_form", fake_write)

    res = backend.configure(
        {
            "ssid": "Hallspeak-Audio",
            "wifi_password": "AudiencePass1",
            "channel": 36,
            "htmode": "40",
            "txpower": "high",
            "isolate": True,
            "lan_ip": "10.10.10.2",
            "lan_mask": "255.255.255.0",
            "lan_gw": "10.10.10.1",
            "skip_lan": False,
        }
    )
    assert res["ip_changed"] is True
    assert any(w.get("ipaddr_start") == "10.10.10.100" and w.get("enable") == "off" for w in dhcp_writes)


def test_auto_discovery_finds_factory_wap_on_router_dhcp_lease(monkeypatch: pytest.MonkeyPatch) -> None:
    drv = Wa1201WapDriver()
    monkeypatch.setattr(wa_drv, "has_carrier", lambda _dev: True)
    monkeypatch.setattr(wa_drv, "ensure_kit_ip", lambda *_a, **_k: None)
    monkeypatch.setattr(wa_drv, "ensure_target_route", lambda *_a, **_k: "192.168.0.100/24")
    monkeypatch.setattr(wa_drv, "list_all_interface_ipv4", lambda: [("eth0", "10.10.10.10/24")])
    monkeypatch.setattr(wa_drv, "ping_host", lambda _dev, ip, **_k: ip == "10.10.10.1")
    monkeypatch.setattr(wa_drv, "_neighbor_ips_on_dev", lambda *_a: ["10.10.10.143"])
    monkeypatch.setattr(wa_drv, "_tcp_port_open", lambda _dev, ip, *_a, **_k: ip in ("10.10.10.1", "10.10.10.143"))
    monkeypatch.setattr(
        wa_drv,
        "_probe_wap_identity",
        lambda _dev, ip: "tddp:uninitialized" if ip == "10.10.10.143" else None,
    )

    found_ip, state, used_direct = drv._locate_wap("eth0", "10.10.10.2", "10.10.10.1", "10.10.10.10")
    assert found_ip == "10.10.10.143"
    assert state == "tddp:uninitialized"
    assert used_direct is False


def test_guided_step_by_step_recovery_from_unplugged_and_pinhole_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulate a user with an unplugged cable + stuck WAP walking through Enter checkpoints."""
    drv = Wa1201WapDriver()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr(wa_drv.os, "geteuid", lambda: 0)
    monkeypatch.setattr(wa_drv.time, "sleep", lambda _s: None)
    monkeypatch.setattr(wa_drv, "detect_ethernet_device", lambda: "eth0")
    monkeypatch.setattr(wa_drv, "ensure_kit_ip", lambda *_a, **_k: None)
    monkeypatch.setattr(wa_drv, "ensure_target_route", lambda *_a, **_k: "192.168.0.100/24")
    monkeypatch.setattr(wa_drv, "cleanup_target_routes", lambda *_a, **_k: None)
    monkeypatch.setattr(wa_drv, "list_all_interface_ipv4", lambda: [("eth0", "10.10.10.10/24")])
    monkeypatch.setattr(wa_drv, "_neighbor_ips_on_dev", lambda *_a: [])
    monkeypatch.setattr(wa_drv.subprocess, "run", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "", ""))

    @hw_base.contextlib.contextmanager
    def noop_guard(*_a: Any, **_k: Any) -> Any:
        yield

    monkeypatch.setattr(wa_drv, "nm_unmanaged_guard", noop_guard)

    # Phase progression driven by user pressing Enter at each guided step:
    # Step 1 (link recovery Enter) -> carrier becomes True, but WAP still silent
    # Step 2a (WAP steady Enter) -> steady
    # Step 2b (8-10s pinhole hold Enter) -> carrier drops once, comes back up, WAP appears at 192.168.0.254!
    # Final switch prompt -> user types 's' to finish standalone
    prompts_seen: List[str] = []
    stage = {"step": 0, "post_reset_polls": 0, "configured": False}

    def fake_input(prompt: str = "") -> str:
        prompts_seen.append(prompt)
        stage["step"] += 1
        if stage["step"] >= 4:
            return "s"
        return ""

    monkeypatch.setattr("builtins.input", fake_input)

    def fake_carrier(_dev: str) -> bool:
        if stage["step"] == 0:
            return False
        if stage["step"] == 3:
            stage["post_reset_polls"] += 1
            # First poll after releasing Reset shows link drop, confirming hardware reboot!
            return stage["post_reset_polls"] > 2
        return True

    monkeypatch.setattr(wa_drv, "has_carrier", fake_carrier)
    monkeypatch.setattr(
        wa_drv,
        "sniff_wire_activity",
        lambda *_a, **_k: hw_base.WireObservation(
            peer_macs={"aa:bb:cc:11:22:33"} if stage["step"] >= 3 else set(),
            dhcp_discover_macs={"aa:bb:cc:11:22:33"} if stage["step"] >= 3 else set(),
        ),
    )

    # Speed up monotonic clock in _listen_and_locate while WAP is silent before reset
    clock = {"now": 100.0}

    def fake_monotonic() -> float:
        clock["now"] += 12.0 if stage["step"] < 3 else 1.0
        return clock["now"]

    monkeypatch.setattr(wa_drv.time, "monotonic", fake_monotonic)

    def fake_ping(_dev: str, ip: str, **_k: Any) -> bool:
        if stage["configured"] and ip == "10.10.10.2":
            return True
        if stage["step"] >= 3 and stage["post_reset_polls"] > 2 and ip == "192.168.0.254":
            return True
        return False

    monkeypatch.setattr(wa_drv, "ping_host", fake_ping)
    monkeypatch.setattr(wa_drv, "_tcp_port_open", lambda _dev, ip, *_a, **_k: fake_ping(_dev, ip))

    class FakeBackend:
        def init_password(self, pwd: str) -> None:
            assert pwd == "StrongAdmin99"

        def login(self, pwd: str) -> None:
            assert pwd == "StrongAdmin99"

        def get_info(self) -> Dict[str, Any]:
            return {
                "protocol": "tddp",
                "hardware_version": "TL-WA1201 v3.0",
                "firmware_version": "1.10.90 Build 250806",
                "hw_major": "3",
                "region": "EU",
                "build_date": "20250806",
                "mode": "ap",
                "wifi_2g_enable": "off",
                "wifi_5g_enable": "on",
                "ssid_5g": "Hallspeak-Audio",
                "channel_5g": "36",
                "htmode_5g": "40",
                "wps_enable": "off",
                "portal_enable": "off",
                "dhcp_enable": "off",
                "isolate_5g": "on",
                "lan_ip": "10.10.10.2" if stage["configured"] else "192.168.0.254",
                "psk_key_5g": "",
            }

        def configure(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
            assert cfg["lan_ip"] == "10.10.10.2"
            stage["configured"] = True
            return {"mode_switched": False, "ip_changed": True}

    def fake_connect_backend(host: str, **_k: Any) -> Tuple[Any, Dict[str, Any]]:
        if stage["configured"] and host == "10.10.10.2":
            return FakeBackend(), {"reachable": True, "protocol": "tddp", "state": "initialized"}
        if stage["step"] >= 3 and stage["post_reset_polls"] > 2 and host == "192.168.0.254":
            return FakeBackend(), {"reachable": True, "protocol": "tddp", "state": "uninitialized"}
        raise WapError("unreachable")

    monkeypatch.setattr(wa_drv, "connect_backend", fake_connect_backend)
    monkeypatch.setenv("WAP_PASSWORD", "StrongAdmin99")
    monkeypatch.setenv("WAP_WIFI_PASSWORD", "AudiencePass99")

    drv.configure(skip_update=True)

    # Confirm the operator received clear step-by-step Enter prompts:
    # 1. Link check, 2. Steady Power LED check, 3. 8-10s Pinhole Reset hold, 4. Optional switch reconnect
    assert len(prompts_seen) == 4
    assert "check the Ethernet link" in prompts_seen[0]
    assert "Power LED is steady" in prompts_seen[1]
    assert "8-10s hold" in prompts_seen[2]
    assert stage["configured"] is True


def test_wrong_password_interactive_recovery_allows_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    drv = Wa1201WapDriver()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr(wa_drv.os, "geteuid", lambda: 0)
    monkeypatch.setattr(wa_drv.time, "sleep", lambda _s: None)
    monkeypatch.setattr(wa_drv, "detect_ethernet_device", lambda: "eth0")
    monkeypatch.setattr(wa_drv, "has_carrier", lambda _d: True)
    monkeypatch.setattr(wa_drv, "ensure_kit_ip", lambda *_a, **_k: None)
    monkeypatch.setattr(wa_drv, "ensure_target_route", lambda *_a, **_k: None)
    monkeypatch.setattr(wa_drv, "cleanup_target_routes", lambda *_a, **_k: None)
    monkeypatch.setattr(wa_drv, "list_all_interface_ipv4", lambda: [("eth0", "10.10.10.10/24")])
    monkeypatch.setattr(wa_drv, "ping_host", lambda _d, ip, **_k: ip == "10.10.10.2")
    monkeypatch.setattr(wa_drv, "_tcp_port_open", lambda _d, ip, *_a, **_k: ip == "10.10.10.2")
    monkeypatch.setattr(wa_drv.subprocess, "run", lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, "", ""))

    @hw_base.contextlib.contextmanager
    def noop_guard(*_a: Any, **_k: Any) -> Any:
        yield

    monkeypatch.setattr(wa_drv, "nm_unmanaged_guard", noop_guard)

    # First getpass gives wrong password -> menu choice "1" -> second getpass gives right password
    pw_inputs = iter(["WrongPass123", "RightPass123"])
    monkeypatch.setattr(wa_drv.getpass, "getpass", lambda _p="": next(pw_inputs))
    monkeypatch.setattr("builtins.input", lambda _p="": "1")

    class FakeAuthBackend:
        def login(self, pwd: str) -> None:
            if pwd != "RightPass123":
                raise WapAuthError("TDDP login failed: code=-40401")

        def get_info(self) -> Dict[str, Any]:
            return {
                "protocol": "tddp",
                "hardware_version": "TL-WA1201 v3.0",
                "firmware_version": "1.10.90 Build 250806",
                "hw_major": "3",
                "region": "EU",
                "build_date": "20250806",
                "mode": "ap",
                "wifi_2g_enable": "off",
                "wifi_5g_enable": "on",
                "ssid_5g": "Hallspeak-Audio",
                "channel_5g": "36",
                "htmode_5g": "40",
                "wps_enable": "off",
                "portal_enable": "off",
                "dhcp_enable": "off",
                "isolate_5g": "on",
                "lan_ip": "10.10.10.2",
                "psk_key_5g": "ExistingWifiPass123",
            }

        def configure(self, _cfg: Dict[str, Any]) -> Dict[str, Any]:
            return {"mode_switched": False, "ip_changed": False}

    monkeypatch.setattr(
        wa_drv,
        "connect_backend",
        lambda host, **_k: (FakeAuthBackend(), {"reachable": True, "protocol": "tddp", "state": "initialized"}),
    )
    monkeypatch.setenv("WAP_WIFI_PASSWORD", "ExistingWifiPass123")

    drv.configure(skip_update=True)


def test_kit_tui_enter_action_invokes_wap_driver_configure(monkeypatch: pytest.MonkeyPatch) -> None:
    from hallspeak_kit.tui import build_role_action
    from hardware.registry import HardwareRegistry

    reg = HardwareRegistry()
    called: Dict[str, Any] = {}

    def fake_configure(**kwargs: Any) -> None:
        called.update(kwargs)

    monkeypatch.setattr(Wa1201WapDriver, "configure", staticmethod(fake_configure))
    role = {
        "category": "wap",
        "label": "WAP",
        "model_id": "wa1201",
        "model_name": "TP-Link TL-WA1201",
        "state": "NEEDS_FIX",
        "fixable": True,
        "checks": [{"status": "FAIL", "name": "WAP reachability", "detail": "No reply", "fixable": True}],
    }
    title, action = build_role_action(reg, role)
    assert "WAP" in title
    assert action() == 0
    assert called["final_ip"] == "10.10.10.2"
    assert called["router_ip"] == "10.10.10.1"

