"""TP-Link TL-WA1201 Wireless Access Point hardware driver."""

from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional, Tuple

from hardware.base import (
    CheckItem,
    WapDriver,
    detect_ethernet_device,
    ensure_kit_ip,
    has_carrier,
    list_ipv4_cidrs,
    ping_host,
    strip_non_kit_ips,
    strip_subnet_ips,
    temporary_subnet,
)

from .wa1201_api import (
    ALLOWED_NON_DFS_5G_CHANNELS,
    HttpTransport,
    WapAuthError,
    WapError,
    connect_backend,
    discover_and_cache_firmware,
    extract_firmware_file,
    validate_firmware_matches_hardware,
)

CACHE_DIR = Path("/var/cache/hallspeak/wa1201")


def _probe_api_state(eth_dev: str, ip: str) -> str:
    """Return ``<protocol>:<state>`` (e.g. ``luci:initialized``) or ``unknown``."""
    try:
        _, info = connect_backend(ip, port=80, interface=eth_dev)
        if info.get("reachable"):
            return f"{info.get('protocol', 'api')}:{info.get('state', 'unknown')}"
    except WapError:
        pass
    return "unknown"


def _http_port_listening(eth_dev: str, ip: str) -> bool:
    try:
        http_client = HttpTransport(ip, 80, interface=eth_dev if os.geteuid() == 0 else None)
        status, _, _ = http_client.request("HEAD", "/", timeout=2.0)
        return status > 0
    except WapError:
        return False


class Wa1201WapDriver(WapDriver):
    """Hardware driver for TP-Link TL-WA1201 (LuCI v1/v2 and MERProxy/TDDP v3+)."""

    driver_id: ClassVar[str] = "wa1201"
    driver_name: ClassVar[str] = "TP-Link TL-WA1201"
    factory_ip: ClassVar[str] = "192.168.0.254"
    factory_setup_cidr: ClassVar[str] = "192.168.0.100/24"
    lan_port_label: ClassVar[str] = "LAN"
    power_spec: ClassVar[str] = "12V DC barrel"

    def check(self) -> List[CheckItem]:
        wap_final_ip = os.environ.get("WAP_FINAL_IP", "10.10.10.2")
        eth_dev = detect_ethernet_device()
        if not eth_dev:
            return [CheckItem("FAIL", "Ethernet interface", "No wired Ethernet port detected on laptop", False)]

        results: List[CheckItem] = []
        carrier = has_carrier(eth_dev)

        if carrier and ping_host(eth_dev, wap_final_ip, count=1, timeout=1):
            results.append(CheckItem("OK", "WAP static IP", f"Reachable at {wap_final_ip} on {eth_dev}", False))
            api_state = _probe_api_state(eth_dev, wap_final_ip)
            if api_state.endswith(":initialized"):
                proto = api_state.split(":", 1)[0]
                results.append(
                    CheckItem("OK", "Admin initialization", f"Initialized ({proto}) at http://{wap_final_ip}", False)
                )
            elif api_state.endswith(":uninitialized"):
                proto = api_state.split(":", 1)[0]
                results.append(
                    CheckItem(
                        "FAIL",
                        "Admin initialization",
                        f"Uninitialized ({proto}) at {wap_final_ip} (run WAP setup)",
                        True,
                    )
                )
            elif _http_port_listening(eth_dev, wap_final_ip):
                results.append(
                    CheckItem("OK", "WAP management UI", f"HTTP listening at http://{wap_final_ip}", False)
                )
            else:
                results.append(
                    CheckItem(
                        "WARN",
                        "WAP management UI",
                        f"Ping succeeded at {wap_final_ip}, but HTTP :80 did not respond",
                        False,
                    )
                )
        else:
            found_factory = False
            factory_state = "unknown"
            if os.geteuid() == 0 and carrier:
                with temporary_subnet(eth_dev, self.factory_setup_cidr):
                    if ping_host(eth_dev, self.factory_ip, count=1, timeout=1):
                        found_factory = True
                        factory_state = _probe_api_state(eth_dev, self.factory_ip)

            if found_factory:
                results.append(
                    CheckItem(
                        "FAIL",
                        "WAP configuration",
                        f"Factory {self.driver_name} detected at {self.factory_ip} ({factory_state}); ready for headless setup -> {wap_final_ip}",
                        True,
                    )
                )
            elif not carrier:
                results.append(
                    CheckItem(
                        "WARN",
                        "WAP reachability",
                        f"Ethernet cable unplugged on {eth_dev} (cannot probe {wap_final_ip})",
                        False,
                    )
                )
            else:
                results.append(
                    CheckItem(
                        "WARN",
                        "WAP reachability",
                        f"No reply at {wap_final_ip} or factory {self.factory_ip} on {eth_dev} (check 12V power & Port 3)",
                        False,
                    )
                )

        if shutil.which("nmcli"):
            radio = subprocess.run(["nmcli", "radio", "wifi"], capture_output=True, text=True, check=False)
            if radio.stdout.strip() == "enabled":
                scan = subprocess.run(
                    ["nmcli", "-t", "-f", "SSID,CHAN,FREQ,SECURITY", "dev", "wifi", "list", "--rescan", "no"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                lines = scan.stdout.splitlines()
                if any(line.upper().startswith("TP-LINK_") for line in lines):
                    results.append(
                        CheckItem(
                            "FAIL",
                            "WAP factory SSID",
                            "Default TP-Link_* SSID is broadcasting on air (run WAP setup)",
                            True,
                        )
                    )

                bad_24 = False
                bad_dfs = False
                good_5 = False
                for line in lines:
                    if not line.startswith("Hallspeak-Audio:"):
                        continue
                    parts = line.split(":")
                    chan = parts[1] if len(parts) > 1 else ""
                    freq = parts[2] if len(parts) > 2 else ""
                    if freq.startswith("2"):
                        bad_24 = True
                    elif chan.isdigit():
                        chan_num = int(chan)
                        if 52 <= chan_num <= 144:
                            bad_dfs = True
                        else:
                            good_5 = True

                if bad_24:
                    results.append(
                        CheckItem(
                            "FAIL",
                            "WAP 2.4 GHz radio",
                            "Hallspeak-Audio is broadcasting on 2.4 GHz (disable 2.4 GHz on WAP)",
                            True,
                        )
                    )
                if bad_dfs:
                    results.append(
                        CheckItem(
                            "FAIL",
                            "WAP 5 GHz channel",
                            "Hallspeak-Audio is on a DFS channel 52-144 (move to 36/40/44/48)",
                            True,
                        )
                    )
                elif good_5:
                    results.append(
                        CheckItem(
                            "OK",
                            "WAP 5 GHz broadcast",
                            "Hallspeak-Audio visible on non-DFS 5 GHz channel",
                            False,
                        )
                    )

        return results

    @staticmethod
    def _prompt_new_admin_password(current_pass: str, new_pass: str, *, allow_keep: bool) -> str:
        if 8 <= len(new_pass) <= 32:
            return new_pass
        while True:
            if allow_keep and 6 <= len(current_pass) <= 32:
                p1 = getpass.getpass(
                    "Choose new WAP admin password after reset (8-32 chars, or Enter to keep current): "
                )
                if not p1:
                    return current_pass
            else:
                p1 = getpass.getpass("Choose new WAP admin password (8-32 ASCII characters): ")
            if not (8 <= len(p1) <= 32):
                print("Admin password must be between 8 and 32 characters.", file=sys.stderr)
                continue
            p2 = getpass.getpass("Confirm new WAP admin password: ")
            if p1 != p2:
                print("Passwords did not match; try again.", file=sys.stderr)
                continue
            return p1

    @staticmethod
    def _prompt_existing_admin_password(host: str, current_pass: str) -> str:
        if current_pass:
            return current_pass
        return getpass.getpass(f"Enter current WAP admin password for http://{host}: ")

    @staticmethod
    def _prompt_wifi_password(ssid: str, wifi_pass: str, existing_psk: str, *, reset: bool) -> str:
        if 8 <= len(wifi_pass) <= 63:
            return wifi_pass
        while True:
            if existing_psk and 8 <= len(existing_psk) <= 63 and not reset:
                p1 = getpass.getpass(
                    f"Enter WPA2 password for '{ssid}' (8-63 chars, or Enter to keep existing): "
                )
                if not p1:
                    return existing_psk
            else:
                p1 = getpass.getpass(f"Choose WPA2 password for '{ssid}' Wi-Fi (8-63 ASCII characters): ")
            if not (8 <= len(p1) <= 63):
                print("Wi-Fi password must be between 8 and 63 characters.", file=sys.stderr)
                continue
            p2 = getpass.getpass(f"Confirm WPA2 password for '{ssid}': ")
            if p1 != p2:
                print("Passwords did not match; try again.", file=sys.stderr)
                continue
            return p1

    @staticmethod
    def _wait_for_api(eth_dev: str, ip: str, max_tries: int = 30) -> str:
        for _ in range(max_tries):
            state = _probe_api_state(eth_dev, ip)
            if state and state != "unknown":
                return state
            time.sleep(2)
        return "unknown"

    def _complete_oobe(
        self,
        eth_dev: str,
        ip: str,
        proto_state: str,
        current_pass: str,
        new_pass: str,
    ) -> Tuple[str, str]:
        print(f"==> WAP at {ip} is factory-fresh ({proto_state}); setting initial admin password via HTTP API...")
        chosen = self._prompt_new_admin_password(current_pass, new_pass, allow_keep=False)
        backend, probe_info = connect_backend(ip, port=80, interface=eth_dev)
        if probe_info.get("state") == "uninitialized":
            backend.init_password(chosen)
        else:
            backend.login(chosen)
        time.sleep(2)
        return chosen, chosen

    def _wait_reboot_and_reacquire(
        self,
        eth_dev: str,
        preferred_ip: str,
        fallback_ip: str,
        current_pass: str,
        new_pass: str,
    ) -> Tuple[str, str, str]:
        print(f"==> Waiting for {self.driver_name} to boot back up...")
        found_ip = ""
        for _ in range(90):
            if ping_host(eth_dev, preferred_ip, count=1, timeout=1):
                found_ip = preferred_ip
                break
            if fallback_ip and fallback_ip != preferred_ip and ping_host(eth_dev, fallback_ip, count=1, timeout=1):
                found_ip = fallback_ip
                break
            time.sleep(2)

        if not found_ip:
            extra = f" or {fallback_ip}" if fallback_ip else ""
            raise RuntimeError(f"WAP did not respond at {preferred_ip}{extra} within 3 minutes.")

        post_state = self._wait_for_api(eth_dev, found_ip, max_tries=35)
        if post_state == "unknown":
            raise RuntimeError(f"WAP answered ping at {found_ip}, but HTTP management API did not come ready.")
        if post_state.endswith(":uninitialized"):
            current_pass, new_pass = self._complete_oobe(eth_dev, found_ip, post_state, current_pass, new_pass)
        return found_ip, current_pass, new_pass

    @staticmethod
    def _verify_settings(
        eth_dev: str,
        ip: str,
        admin_pass: str,
        *,
        expected_ssid: str,
        expected_channel: int,
        expected_htmode: str,
        expected_isolate: bool,
        expected_ip: str,
    ) -> None:
        backend, _ = connect_backend(ip, port=80, interface=eth_dev)
        backend.login(admin_pass)
        info = backend.get_info()
        problems: List[str] = []
        if info.get("mode") != "ap":
            problems.append(f"mode={info.get('mode')!r} (expected 'ap')")
        if info.get("wifi_2g_enable") != "off":
            problems.append(f"wifi_2g_enable={info.get('wifi_2g_enable')!r} (expected 'off')")
        if info.get("wifi_5g_enable") != "on":
            problems.append(f"wifi_5g_enable={info.get('wifi_5g_enable')!r} (expected 'on')")
        if info.get("ssid_5g") != expected_ssid:
            problems.append(f"ssid_5g={info.get('ssid_5g')!r} (expected {expected_ssid!r})")
        if str(info.get("channel_5g")) != str(expected_channel):
            problems.append(f"channel_5g={info.get('channel_5g')!r} (expected '{expected_channel}')")
        if str(info.get("htmode_5g")) != str(expected_htmode):
            problems.append(f"htmode_5g={info.get('htmode_5g')!r} (expected '{expected_htmode}')")
        if info.get("wps_enable") != "off":
            problems.append(f"wps_enable={info.get('wps_enable')!r} (expected 'off')")
        if info.get("portal_enable") != "off":
            problems.append(f"portal_enable={info.get('portal_enable')!r} (expected 'off')")
        if info.get("dhcp_enable") != "off":
            problems.append(f"dhcp_enable={info.get('dhcp_enable')!r} (expected 'off')")
        want_iso = "on" if expected_isolate else "off"
        if info.get("isolate_5g") != want_iso:
            problems.append(f"isolate_5g={info.get('isolate_5g')!r} (expected {want_iso!r})")
        if info.get("lan_ip") != expected_ip:
            problems.append(f"lan_ip={info.get('lan_ip')!r} (expected {expected_ip!r})")
        if problems:
            raise WapError("Post-configuration verification mismatches: " + "; ".join(problems))

    def configure(
        self,
        *,
        reset: bool = False,
        skip_update: bool = False,
        firmware_path: Optional[str] = None,
        ssid: str = "Hallspeak-Audio",
        channel: int = 36,
        htmode: str = "40",
        txpower: str = "high",
        final_ip: str = "10.10.10.2",
        router_ip: str = "10.10.10.1",
        isolate: bool = True,
        browser_mode: bool = False,
        finish_mode: bool = False,
        target_ip: Optional[str] = None,
    ) -> None:
        wap_final_ip = final_ip or os.environ.get("WAP_FINAL_IP", "10.10.10.2")
        gw_ip = router_ip or os.environ.get("ROUTER_FINAL_IP", "10.10.10.1")
        hallspeak_ip = os.environ.get("HALLSPEAK_IP", "10.10.10.10")

        current_pass = (
            os.environ.get("WAP_CURRENT_PASSWORD")
            or os.environ.get("WA1201_CURRENT_PASSWORD")
            or os.environ.get("WAP_PASSWORD")
            or os.environ.get("WA1201_PASSWORD")
            or ""
        )
        new_pass = os.environ.get("WAP_PASSWORD") or os.environ.get("WA1201_PASSWORD") or ""
        wifi_pass = os.environ.get("WAP_WIFI_PASSWORD") or os.environ.get("WA1201_WIFI_PASSWORD") or ""

        for cmd_name in ("ip", "ping"):
            if not shutil.which(cmd_name):
                raise RuntimeError(f"Required command {cmd_name!r} is not installed.")

        if channel not in ALLOWED_NON_DFS_5G_CHANNELS:
            allowed_str = ", ".join(str(c) for c in sorted(ALLOWED_NON_DFS_5G_CHANNELS))
            raise ValueError(
                f"--channel {channel} is not a valid non-DFS 5 GHz channel (allowed: {allowed_str})."
            )
        if htmode not in ("20", "40", "80"):
            raise ValueError(f"--htmode {htmode} must be 20, 40, or 80.")
        if txpower not in ("high", "middle", "medium", "low"):
            raise ValueError(f"--txpower {txpower} must be high, middle, or low.")
        if firmware_path and not Path(firmware_path).is_file():
            raise FileNotFoundError(f"Firmware file not found: {firmware_path}")

        eth_dev = detect_ethernet_device()
        if not eth_dev:
            raise RuntimeError("Could not detect a wired Ethernet interface on this laptop.")

        if finish_mode:
            strip_non_kit_ips(eth_dev, hallspeak_ip)
            if shutil.which("nmcli"):
                subprocess.run(
                    ["nmcli", "connection", "up", "hallspeak-lan"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            print(f"==> Removed temporary WAP setup IP on {eth_dev}.")
            if ping_host(eth_dev, wap_final_ip, count=2, timeout=1):
                print(f"==> Verified WAP reachable at {wap_final_ip}.")
            else:
                print(
                    f"Note: {wap_final_ip} did not reply yet (verify WAP reboot completed and cable is connected).",
                    file=sys.stderr,
                )
            return

        if browser_mode:
            subprocess.run(["ip", "link", "set", eth_dev, "up"], check=True)
            subprocess.run(["ip", "addr", "replace", self.factory_setup_cidr, "dev", eth_dev], check=True)
            print(f"==> Added temporary setup address {self.factory_setup_cidr} on {eth_dev}.")
            manual_url = f"http://{wap_final_ip}" if ping_host(eth_dev, wap_final_ip) else f"http://{self.factory_ip}"
            print(
                f"Open {manual_url} in a browser, configure Static IP {wap_final_ip}, "
                "then run: sudo ./configure-wap.py --done"
            )
            return

        subprocess.run(["ip", "link", "set", eth_dev, "up"], check=True)
        added_temp_ip = False
        tmp_dir = Path(tempfile.mkdtemp(prefix="wa1201-fw-"))

        def ensure_temp_ip() -> None:
            nonlocal added_temp_ip
            if not any(c.startswith("192.168.0.") for c in list_ipv4_cidrs(eth_dev)):
                subprocess.run(["ip", "addr", "replace", self.factory_setup_cidr, "dev", eth_dev], check=True)
                added_temp_ip = True

        try:
            active_ip = target_ip or ""
            if active_ip:
                if active_ip.startswith("192.168.0."):
                    ensure_temp_ip()
            else:
                print(f"==> Probing for {self.driver_name} on {eth_dev}...")
                if ping_host(eth_dev, wap_final_ip, count=1, timeout=1):
                    active_ip = wap_final_ip
                    print(f"Found WAP on kit IP: {active_ip}")
                else:
                    ensure_temp_ip()
                    if ping_host(eth_dev, self.factory_ip, count=2, timeout=1):
                        active_ip = self.factory_ip
                        print(f"Found factory-default WAP at: {active_ip}")
                    else:
                        raise RuntimeError(
                            f"No response from {wap_final_ip} or {self.factory_ip} on {eth_dev}.\n"
                            f"Check that {self.driver_name} is powered ({self.power_spec}), booted (~45s), "
                            f"and plugged into its {self.lan_port_label} port.\n"
                            "Note: if a router DHCP server was attached when a factory WAP booted, disconnect "
                            f"the router or hold Reset (~8s) so it falls back to {self.factory_ip}."
                        )

            started_uninitialized = False
            api_state = self._wait_for_api(eth_dev, active_ip, max_tries=25)
            if api_state == "unknown":
                raise RuntimeError(
                    f"{active_ip} answered ping, but no supported {self.driver_name} HTTP API responded."
                )

            if api_state.endswith(":uninitialized"):
                started_uninitialized = True
                if reset:
                    print("==> WAP is already in factory-fresh state; skipping redundant reset.")
                current_pass, new_pass = self._complete_oobe(
                    eth_dev, active_ip, api_state, current_pass, new_pass
                )
            else:
                current_pass = self._prompt_existing_admin_password(active_ip, current_pass)
                if reset:
                    new_pass = self._prompt_new_admin_password(current_pass, new_pass, allow_keep=True)
                elif not new_pass:
                    new_pass = current_pass

            print(f"==> Authenticating to {self.driver_name} HTTP API at {active_ip}...")
            try:
                backend, _ = connect_backend(active_ip, port=80, interface=eth_dev)
                backend.login(current_pass)
                info = backend.get_info()
            except WapAuthError as exc:
                raise RuntimeError(
                    f"Authentication to http://{active_ip} failed ({exc}).\n"
                    "If locked out, hold the rear Reset pinhole for ~8 seconds while powered on, wait ~60s, and re-run."
                ) from exc

            if reset and not started_uninitialized:
                print(f"==> Triggering programmatic factory reset on {active_ip}...")
                backend.factory_reset()
                time.sleep(15)
                ensure_temp_ip()
                active_ip, current_pass, new_pass = self._wait_reboot_and_reacquire(
                    eth_dev, self.factory_ip, "", current_pass, new_pass
                )
                backend, _ = connect_backend(active_ip, port=80, interface=eth_dev)
                backend.login(current_pass)
                info = backend.get_info()

            proto = str(info.get("protocol", ""))
            hw_ver = str(info.get("hardware_version", "unknown"))
            fw_ver = str(info.get("firmware_version", "unknown"))
            hw_major = str(info.get("hw_major", ""))
            region = str(info.get("region", ""))
            build_date = str(info.get("build_date", ""))
            existing_psk = str(info.get("psk_key_5g", ""))
            region_tag = f" [{region}]" if region else ""
            print(f"==> Connected ({proto}): hardware={hw_ver!r}{region_tag}, firmware={fw_ver!r}")

            if not skip_update:
                fw_bin_to_flash = ""
                fw_target_label = ""
                if firmware_path:
                    fw_bin_to_flash = extract_firmware_file(firmware_path, str(tmp_dir))
                    fw_target_label = os.path.basename(fw_bin_to_flash)
                else:
                    CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    fetch_res = discover_and_cache_firmware(
                        hw_major=hw_major,
                        region=region,
                        protocol=proto,
                        current_build=build_date,
                        cache_dir=str(CACHE_DIR),
                    )
                    f_status = str(fetch_res.get("status", ""))
                    if f_status == "up_to_date":
                        print(f"==> Firmware is already up to date (build {build_date}).")
                    elif f_status == "ready":
                        fw_bin_to_flash = str(fetch_res.get("bin_path", ""))
                        fw_target_label = str(fetch_res.get("build_date", ""))
                        print(
                            f"==> Newer {self.driver_name} firmware available: build {build_date or 'unknown'} -> {fw_target_label}"
                        )
                    elif f_status == "offline":
                        print(f"==> {fetch_res.get('reason')}; continuing without firmware upgrade.")
                    else:
                        print(
                            f"==> Skipping automatic firmware lookup ({fetch_res.get('reason')}); pass --fw FILE.bin/.zip to flash manually."
                        )

                if fw_bin_to_flash:
                    print(
                        f"==> Uploading and flashing firmware ({fw_target_label}; do NOT unplug 12V power, takes ~2-3 minutes)..."
                    )
                    validate_firmware_matches_hardware(fw_bin_to_flash, hw_major)
                    backend, _ = connect_backend(active_ip, port=80, interface=eth_dev)
                    backend.login(current_pass)
                    backend.flash_firmware(fw_bin_to_flash)
                    time.sleep(25)
                    ensure_temp_ip()
                    active_ip, current_pass, new_pass = self._wait_reboot_and_reacquire(
                        eth_dev, active_ip, self.factory_ip, current_pass, new_pass
                    )
                    backend, _ = connect_backend(active_ip, port=80, interface=eth_dev)
                    backend.login(current_pass)
                    info = backend.get_info()
                    print(f"==> WAP running firmware: {info.get('firmware_version', 'unknown')}")

            wifi_pass = self._prompt_wifi_password(ssid, wifi_pass, existing_psk, reset=reset)

            cfg_payload: Dict[str, Any] = {
                "ssid": ssid,
                "wifi_password": wifi_pass,
                "channel": channel,
                "htmode": htmode,
                "txpower": txpower,
                "isolate": isolate,
                "lan_ip": wap_final_ip,
                "lan_mask": "255.255.255.0",
                "lan_gw": gw_ip,
                "skip_lan": False,
            }

            print(f"==> Applying Hallspeak Access Point configuration on {active_ip}...")
            backend, _ = connect_backend(active_ip, port=80, interface=eth_dev)
            backend.login(current_pass)
            cfg_res = backend.configure(cfg_payload)

            if cfg_res.get("mode_switched"):
                print("==> Switched Operation Mode to Access Point; waiting for WAP to reload...")
                time.sleep(12)
                ensure_temp_ip()
                active_ip, current_pass, new_pass = self._wait_reboot_and_reacquire(
                    eth_dev, active_ip, self.factory_ip, current_pass, new_pass
                )
                print(f"==> Applying wireless, isolation, DHCP, and static IP settings on {active_ip}...")
                backend, _ = connect_backend(active_ip, port=80, interface=eth_dev)
                backend.login(current_pass)
                backend.configure(cfg_payload)

            strip_subnet_ips(eth_dev, "192.168.0.")
            added_temp_ip = False
            ensure_kit_ip(eth_dev, hallspeak_ip)

            print(f"==> Waiting for {self.driver_name} to answer at {wap_final_ip}...")
            reachable = False
            for _ in range(45):
                if ping_host(eth_dev, wap_final_ip, count=1, timeout=1):
                    reachable = True
                    break
                time.sleep(1)

            if not reachable:
                raise RuntimeError(
                    f"WAP did not answer ping at {wap_final_ip} within 45s (give it another 20s or power-cycle it)."
                )

            if self._wait_for_api(eth_dev, wap_final_ip, max_tries=20) == "unknown":
                raise RuntimeError(f"WAP answered ping at {wap_final_ip}, but HTTP API did not respond in time.")

            print(f"==> Verifying applied settings via HTTP API at {wap_final_ip}...")
            self._verify_settings(
                eth_dev,
                wap_final_ip,
                current_pass,
                expected_ssid=ssid,
                expected_channel=channel,
                expected_htmode=htmode,
                expected_isolate=isolate,
                expected_ip=wap_final_ip,
            )

            iso_label = "enabled" if isolate else "disabled"
            print(
                f"\n{self.driver_name} initialized, configured, and verified at {wap_final_ip}.\n"
                "- Operation Mode: Access Point (internal DHCP server, WPS, Captive Portal, Guest Wi-Fi: disabled)\n"
                "- 2.4 GHz Radio: disabled\n"
                f"- 5 GHz Radio: {ssid!r} | WPA2-PSK/AES | Channel {channel} ({htmode} MHz) | TX Power: {txpower}\n"
                f"- Airtime & Isolation: WMM enabled | Short GI enabled | AP Isolation {iso_label}\n"
                f"- Static LAN IP: {wap_final_ip}/24 (gateway {gw_ip})"
            )
        finally:
            if added_temp_ip:
                subprocess.run(
                    ["ip", "addr", "del", self.factory_setup_cidr, "dev", eth_dev],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            shutil.rmtree(tmp_dir, ignore_errors=True)
