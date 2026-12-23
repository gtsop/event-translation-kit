"""TP-Link TL-WA1201 Wireless Access Point hardware driver."""

from __future__ import annotations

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
    install_signal_handlers,
    list_ipv4_cidrs,
    ping_host,
    prompt_existing_secret,
    prompt_new_secret,
    strip_non_kit_ips,
    strip_subnet_ips,
    temporary_subnet,
    wait_for_ping,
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
    verify_wap_info,
)

CACHE_DIR = Path("/var/cache/hallspeak/wa1201")


def _probe_api_state(eth_dev: str, ip: str) -> str:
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
    driver_id: ClassVar[str] = "wa1201"
    driver_name: ClassVar[str] = "TP-Link TL-WA1201"
    factory_ip: ClassVar[str] = "192.168.0.254"
    factory_setup_cidr: ClassVar[str] = "192.168.0.100/24"
    lan_port_label: ClassVar[str] = "LAN"
    power_spec: ClassVar[str] = "12V DC barrel"

    def check(self) -> List[CheckItem]:
        wap_final_ip = os.environ.get("WAP_FINAL_IP", "10.10.10.2")
        want_ssid = os.environ.get("WAP_SSID", "Hallspeak-Audio")
        eth_dev = detect_ethernet_device()
        if not eth_dev:
            return [CheckItem("FAIL", "Ethernet interface", "No wired Ethernet port detected on laptop")]

        results: List[CheckItem] = []
        carrier = has_carrier(eth_dev)

        if carrier and ping_host(eth_dev, wap_final_ip, count=1, timeout=1):
            results.append(CheckItem("OK", "WAP static IP", f"Reachable at {wap_final_ip} on {eth_dev}"))
            api_state = _probe_api_state(eth_dev, wap_final_ip)
            if api_state.endswith(":initialized"):
                proto = api_state.split(":", 1)[0]
                results.append(
                    CheckItem("OK", "Admin initialization", f"Initialized ({proto}) at http://{wap_final_ip}")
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
                results.append(CheckItem("OK", "WAP management UI", f"HTTP listening at http://{wap_final_ip}"))
            else:
                results.append(
                    CheckItem(
                        "WARN",
                        "WAP management UI",
                        f"Ping succeeded at {wap_final_ip}, but HTTP :80 did not respond",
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
                        f"Factory {self.driver_name} detected at {self.factory_ip} ({factory_state}); ready for setup -> {wap_final_ip}",
                        True,
                    )
                )
            elif not carrier:
                results.append(
                    CheckItem(
                        "WARN",
                        "WAP reachability",
                        f"Ethernet cable unplugged on {eth_dev} (cannot probe {wap_final_ip})",
                    )
                )
            else:
                results.append(
                    CheckItem(
                        "WARN",
                        "WAP reachability",
                        f"No reply at {wap_final_ip} or factory {self.factory_ip} on {eth_dev} (check 12V power & Port 3)",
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
                    parts = line.rsplit(":", 3)
                    if len(parts) < 4:
                        continue
                    ssid_raw, chan, freq, _ = parts
                    if ssid_raw.replace("\\:", ":") != want_ssid:
                        continue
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
                            f"{want_ssid} is broadcasting on 2.4 GHz (disable 2.4 GHz on WAP)",
                            True,
                        )
                    )
                if bad_dfs:
                    results.append(
                        CheckItem(
                            "FAIL",
                            "WAP 5 GHz channel",
                            f"{want_ssid} is on a DFS channel 52-144 (move to 36/40/44/48)",
                            True,
                        )
                    )
                elif good_5:
                    results.append(
                        CheckItem("OK", "WAP 5 GHz broadcast", f"{want_ssid} visible on non-DFS 5 GHz channel")
                    )

        return results

    @staticmethod
    def _wait_for_api(eth_dev: str, ip: str, max_tries: int = 30) -> str:
        for _ in range(max_tries):
            state = _probe_api_state(eth_dev, ip)
            if state and state != "unknown":
                return state
            time.sleep(2)
        return "unknown"

    def _complete_oobe(self, eth_dev: str, ip: str, proto_state: str, new_pass: str) -> Tuple[str, str]:
        print(f"==> WAP at {ip} is factory-fresh ({proto_state}); setting initial admin password...")
        chosen = prompt_new_secret(
            "WAP admin password",
            preset=new_pass,
            min_len=8,
            max_len=32,
            ascii_only=True,
            env_hint="WAP_PASSWORD",
        )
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
            current_pass, new_pass = self._complete_oobe(eth_dev, found_ip, post_state, new_pass)
        return found_ip, current_pass, new_pass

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
        install_signal_handlers()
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
        tmp_dir = Path(tempfile.mkdtemp(prefix="wa1201-fw-"))

        def ensure_temp_ip() -> None:
            if not any(c.startswith("192.168.0.") for c in list_ipv4_cidrs(eth_dev)):
                subprocess.run(["ip", "addr", "replace", self.factory_setup_cidr, "dev", eth_dev], check=True)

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
                current_pass, new_pass = self._complete_oobe(eth_dev, active_ip, api_state, new_pass)
            else:
                current_pass = prompt_existing_secret(
                    f"Enter current WAP admin password for http://{active_ip}: ",
                    current_pass,
                    "WAP_CURRENT_PASSWORD or WAP_PASSWORD",
                )
                if reset:
                    new_pass = prompt_new_secret(
                        "new WAP admin password after reset",
                        preset=new_pass,
                        keep_value=current_pass,
                        allow_keep=True,
                        min_len=8,
                        max_len=32,
                        ascii_only=True,
                        env_hint="WAP_PASSWORD",
                    )
                elif not new_pass and 8 <= len(current_pass) <= 32:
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
                        f"==> Uploading and flashing firmware ({fw_target_label}; do NOT unplug 12V power, ~2-3 minutes)..."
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

            wifi_pass = prompt_new_secret(
                f"WPA2 password for {ssid!r}",
                preset=wifi_pass,
                keep_value="" if reset else existing_psk,
                allow_keep=not reset,
                min_len=8,
                max_len=63,
                ascii_only=True,
                env_hint="WAP_WIFI_PASSWORD",
            )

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
            ensure_kit_ip(eth_dev, hallspeak_ip)

            print(f"==> Waiting for {self.driver_name} to answer at {wap_final_ip}...")
            if not wait_for_ping(eth_dev, wap_final_ip, attempts=45, interval=1.0):
                raise RuntimeError(
                    f"WAP did not answer ping at {wap_final_ip} within 45s (give it another 20s or power-cycle it)."
                )

            if self._wait_for_api(eth_dev, wap_final_ip, max_tries=20) == "unknown":
                raise RuntimeError(f"WAP answered ping at {wap_final_ip}, but HTTP API did not respond in time.")

            print(f"==> Verifying applied settings via HTTP API at {wap_final_ip}...")
            backend, _ = connect_backend(wap_final_ip, port=80, interface=eth_dev)
            backend.login(current_pass)
            verify_wap_info(
                backend.get_info(),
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
            if os.geteuid() == 0:
                strip_subnet_ips(eth_dev, "192.168.0.")
            shutil.rmtree(tmp_dir, ignore_errors=True)
