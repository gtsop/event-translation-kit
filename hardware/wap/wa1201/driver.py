"""TP-Link TL-WA1201 Wireless Access Point hardware driver."""

from __future__ import annotations

import concurrent.futures
import getpass
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional, Sequence, Set, Tuple

from hardware.base import (
    BoundHTTPConnection,
    CheckItem,
    WapDriver,
    cleanup_target_routes,
    detect_ethernet_device,
    ensure_kit_ip,
    ensure_target_route,
    has_carrier,
    install_signal_handlers,
    list_all_interface_ipv4,
    nm_unmanaged_guard,
    ping_host,
    prompt_choice,
    prompt_existing_secret,
    prompt_new_secret,
    prompt_step,
    read_sysfs_net,
    sniff_wire_activity,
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
    inspect_http_banner,
    validate_firmware_matches_hardware,
    verify_wap_info,
)

CACHE_DIR = Path("/var/cache/hallspeak/wa1201")


def _probe_api_state(eth_dev: str, ip: str) -> str:
    iface = eth_dev if os.geteuid() == 0 else None
    try:
        _, info = connect_backend(ip, port=80, interface=iface)
        if info.get("reachable"):
            return f"{info.get('protocol', 'api')}:{info.get('state', 'unknown')}"
    except WapError:
        pass
    return "unknown"


def _http_port_listening(eth_dev: str, ip: str, timeout: float = 2.0) -> bool:
    try:
        http_client = HttpTransport(ip, 80, interface=eth_dev if os.geteuid() == 0 else None)
        status, _, _ = http_client.request("HEAD", "/", timeout=timeout)
        return status > 0
    except WapError:
        return False


def _tcp_port_open(eth_dev: str, ip: str, port: int = 80, timeout: float = 0.3) -> bool:
    conn = BoundHTTPConnection(
        host=ip,
        port=port,
        timeout=timeout,
        interface=eth_dev if os.geteuid() == 0 else None,
    )
    try:
        conn.connect()
        return True
    except OSError:
        return False
    finally:
        conn.close()


def _neighbor_ips_on_dev(eth_dev: str, prefix: str, skip_ips: Set[str]) -> List[str]:
    proc = subprocess.run(
        ["ip", "-4", "neigh", "show", "dev", eth_dev],
        capture_output=True,
        text=True,
        check=False,
    )
    found: List[str] = []
    for line in proc.stdout.splitlines():
        parts = line.split()
        if not parts:
            continue
        ip = parts[0]
        if ip.startswith(prefix + ".") and ip not in skip_ips and "FAILED" not in line:
            found.append(ip)
    return found


def _probe_wap_identity(eth_dev: str, ip: str) -> Optional[str]:
    """Return ``<proto>:<state>`` or ``web:unknown`` if ``ip`` is a TP-Link WAP, else None."""
    state = _probe_api_state(eth_dev, ip)
    if state != "unknown":
        return state
    banner = inspect_http_banner(
        ip, port=80, interface=eth_dev if os.geteuid() == 0 else None, timeout=1.5
    )
    if banner.get("is_tplink_ui"):
        return "web:unknown"
    return None


def _scan_subnet_for_wap(
    eth_dev: str,
    prefix: str,
    skip_ips: Set[str],
    *,
    tcp_timeout: float = 0.28,
) -> Optional[Tuple[str, str]]:
    """Scan ``<prefix>.2..254`` on ``eth_dev`` for a TL-WA1201 HTTP management endpoint."""
    for nip in _neighbor_ips_on_dev(eth_dev, prefix, skip_ips):
        if _tcp_port_open(eth_dev, nip, 80, timeout=tcp_timeout):
            ident = _probe_wap_identity(eth_dev, nip)
            if ident:
                return nip, ident

    candidates = [
        f"{prefix}.{host}" for host in range(2, 255) if f"{prefix}.{host}" not in skip_ips
    ]
    open_ips: List[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=48) as pool:
        fut_map = {
            pool.submit(_tcp_port_open, eth_dev, ip, 80, tcp_timeout): ip for ip in candidates
        }
        for fut in concurrent.futures.as_completed(fut_map):
            ip = fut_map[fut]
            try:
                if fut.result():
                    open_ips.append(ip)
            except Exception:
                continue

    for ip in sorted(open_ips, key=lambda x: int(x.rsplit(".", 1)[1])):
        ident = _probe_wap_identity(eth_dev, ip)
        if ident:
            return ip, ident
    return None


class Wa1201WapDriver(WapDriver):
    driver_id: ClassVar[str] = "wa1201"
    driver_name: ClassVar[str] = "TP-Link TL-WA1201"
    factory_ip: ClassVar[str] = "192.168.0.254"
    factory_setup_cidr: ClassVar[str] = "192.168.0.100/24"
    lan_port_label: ClassVar[str] = "LAN"
    power_spec: ClassVar[str] = "12V DC barrel"

    def check(self) -> List[CheckItem]:
        wap_final_ip = os.environ.get("WAP_FINAL_IP", "10.10.10.2")
        router_ip = os.environ.get("ROUTER_FINAL_IP", "10.10.10.1")
        hallspeak_ip = os.environ.get("HALLSPEAK_IP", "10.10.10.10")
        want_ssid = os.environ.get("WAP_SSID", "Hallspeak-Audio")
        eth_dev = detect_ethernet_device()
        if not eth_dev:
            return [CheckItem("FAIL", "Ethernet interface", "No wired Ethernet port detected on laptop")]

        results: List[CheckItem] = []
        carrier = has_carrier(eth_dev)

        if carrier and (
            ping_host(eth_dev, wap_final_ip, count=1, timeout=1)
            or _tcp_port_open(eth_dev, wap_final_ip, 80, timeout=0.5)
        ):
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
                        True,
                    )
                )
        else:
            found_ip = ""
            found_state = "unknown"
            found_via = ""
            if os.geteuid() == 0 and carrier:
                with temporary_subnet(eth_dev, self.factory_setup_cidr, self.factory_ip):
                    if ping_host(eth_dev, self.factory_ip, count=1, timeout=1) or _tcp_port_open(
                        eth_dev, self.factory_ip, 80, timeout=0.5
                    ):
                        ident = _probe_wap_identity(eth_dev, self.factory_ip)
                        if ident or ping_host(eth_dev, self.factory_ip, count=1, timeout=1):
                            found_ip = self.factory_ip
                            found_state = ident or "unknown"
                            found_via = "factory IP"

                if not found_ip:
                    kit_prefix = ".".join(wap_final_ip.split(".")[:3])
                    with temporary_subnet(eth_dev, f"{hallspeak_ip}/24", wap_final_ip):
                        dhcp_hit = _scan_subnet_for_wap(
                            eth_dev,
                            kit_prefix,
                            {hallspeak_ip, router_ip, wap_final_ip},
                        )
                    if dhcp_hit:
                        found_ip, found_state = dhcp_hit
                        found_via = "DHCP lease"

            if found_ip:
                results.append(
                    CheckItem(
                        "FAIL",
                        "WAP configuration",
                        f"{self.driver_name} detected at {found_via} {found_ip} ({found_state}); ready for setup -> {wap_final_ip}",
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
                        "FAIL",
                        "WAP reachability",
                        f"No reply at {wap_final_ip}, {self.factory_ip}, or router DHCP pool on {eth_dev} (run WAP setup for guided recovery)",
                        True,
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
            ensure_target_route(eth_dev, ip)
            ident = _probe_wap_identity(eth_dev, ip)
            if ident:
                return ident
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
            allow_spaces=False,
            env_hint="WAP_PASSWORD",
        )
        ensure_target_route(eth_dev, ip)
        ping_host(eth_dev, ip, count=1, timeout=1)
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
        *,
        hallspeak_ip: str = "10.10.10.10",
        router_ip: str = "10.10.10.1",
        wap_final_ip: str = "10.10.10.2",
    ) -> Tuple[str, str, str]:
        print(f"==> Waiting for {self.driver_name} to boot back up...")
        kit_prefix = ".".join(wap_final_ip.split(".")[:3])
        found_ip = ""

        for attempt in range(90):
            ensure_kit_ip(eth_dev, hallspeak_ip)
            for cand in (preferred_ip, fallback_ip):
                if cand:
                    ensure_target_route(eth_dev, cand)

            if not has_carrier(eth_dev):
                time.sleep(2)
                continue

            for cand in (preferred_ip, fallback_ip):
                if not cand:
                    continue
                if ping_host(eth_dev, cand, count=1, timeout=1) or _tcp_port_open(
                    eth_dev, cand, 80, timeout=0.5
                ):
                    found_ip = cand
                    break
            if found_ip:
                break

            if attempt >= 4 and attempt % 5 == 0:
                dhcp_hit = _scan_subnet_for_wap(
                    eth_dev,
                    kit_prefix,
                    {hallspeak_ip, router_ip},
                )
                if dhcp_hit:
                    found_ip = dhcp_hit[0]
                    print(f"==> Re-acquired {self.driver_name} at router DHCP address {found_ip}.")
                    break

            time.sleep(2)

        if not found_ip:
            extra = f", {fallback_ip}," if (fallback_ip and fallback_ip != preferred_ip) else ""
            raise RuntimeError(
                f"WAP did not respond at {preferred_ip}{extra} or {kit_prefix}.x within 3 minutes."
            )

        post_state = self._wait_for_api(eth_dev, found_ip, max_tries=35)
        if post_state in ("unknown", "web:unknown"):
            raise RuntimeError(f"WAP answered at {found_ip}, but HTTP management API did not come ready.")
        if post_state.endswith(":uninitialized"):
            current_pass, new_pass = self._complete_oobe(eth_dev, found_ip, post_state, new_pass)
        return found_ip, current_pass, new_pass

    def _probe_direct_candidates(
        self,
        eth_dev: str,
        wap_final_ip: str,
        gw_ip: str,
        hallspeak_ip: str,
        extra_ips: Sequence[str] = (),
    ) -> Optional[Tuple[str, str, str]]:
        """Check primary WAP addresses and router DHCP pool. Returns ``(ip, state, source)``."""
        ensure_kit_ip(eth_dev, hallspeak_ip)
        ensure_target_route(eth_dev, self.factory_ip)

        wifi_ips = {
            cidr.split("/", 1)[0]
            for iface, cidr in list_all_interface_ipv4()
            if iface not in (eth_dev, "lo")
        }
        other_192_0 = any(ip.startswith("192.168.0.") for ip in wifi_ips)

        direct_list: List[Tuple[str, str]] = [
            (wap_final_ip, "kit IP"),
            (self.factory_ip, "factory IP"),
        ]
        if not other_192_0:
            direct_list.append(("192.168.0.1", "alternate TP-Link IP"))
        for xip in extra_ips:
            if xip not in {ip for ip, _ in direct_list} and xip not in (hallspeak_ip, gw_ip):
                direct_list.append((xip, "wire-detected IP"))

        for cand_ip, label in direct_list:
            ensure_target_route(eth_dev, cand_ip)
            if ping_host(eth_dev, cand_ip, count=1, timeout=1) or _tcp_port_open(
                eth_dev, cand_ip, 80, timeout=0.5
            ):
                ident = _probe_wap_identity(eth_dev, cand_ip)
                if ident:
                    return cand_ip, ident, label

        kit_prefix = ".".join(wap_final_ip.split(".")[:3])
        dhcp_hit = _scan_subnet_for_wap(
            eth_dev,
            kit_prefix,
            {hallspeak_ip, gw_ip, wap_final_ip},
        )
        if dhcp_hit:
            return dhcp_hit[0], dhcp_hit[1], "router DHCP lease"

        return None

    def _guided_link_recovery(self, eth_dev: str) -> bool:
        """Walk the operator step-by-step until ``eth_dev`` has physical Ethernet carrier."""
        non_tty_msg = (
            f"No Ethernet link detected on {eth_dev}. Verify {self.driver_name} has {self.power_spec} power, "
            f"its rear power button is ON, and an Ethernet cable is plugged into its {self.lan_port_label} port."
        )
        attempt = 0
        while not has_carrier(eth_dev):
            attempt += 1
            if attempt == 1:
                prompt_step(
                    f"\n[Diagnosis] Laptop Ethernet port ({eth_dev}) has NO physical link signal.\n"
                    f"The cable is unplugged, plugged into an unpowered device, or the {self.driver_name} is off.\n\n"
                    f"Step 1: Connect power and direct Ethernet cable\n"
                    f"  1. Plug the {self.power_spec} adapter into the {self.driver_name} and check that its front Power LED is lit.\n"
                    f"     (If all LEDs are dark, press the physical ON/OFF button on the back next to the power jack.)\n"
                    f"  2. Plug an Ethernet cable directly from this laptop ({eth_dev}) into the {self.driver_name} {self.lan_port_label} port.",
                    "--> Do this now, then press Enter to check the Ethernet link (or 'q' to quit): ",
                    non_interactive_error=non_tty_msg,
                )
            else:
                prompt_step(
                    f"\n[Check failed] {eth_dev} still reports no link light.\n"
                    f"  1. Try a different Ethernet patch cable directly between {eth_dev} and the {self.driver_name} {self.lan_port_label} port.\n"
                    f"  2. Confirm the {self.driver_name} Power LED is green (if dark, toggle the rear ON/OFF button or check the wall outlet).",
                    "--> Swap/re-seat the cable and check power, then press Enter to test again (or 'q' to quit): ",
                    non_interactive_error=non_tty_msg,
                )

            subprocess.run(["ip", "link", "set", eth_dev, "up"], check=False)
            print(f"==> Checking {eth_dev} for Ethernet link (waiting up to 15s)...")
            for _ in range(15):
                if has_carrier(eth_dev):
                    break
                time.sleep(1)

        speed = read_sysfs_net(eth_dev, "speed", "")
        speed_note = f" ({speed}Mb/s)" if speed and not speed.startswith("-") else ""
        print(f"==> [OK] Ethernet link active on {eth_dev}{speed_note}.")
        return attempt > 0

    def _listen_and_locate(
        self,
        eth_dev: str,
        wap_final_ip: str,
        gw_ip: str,
        hallspeak_ip: str,
        *,
        max_seconds: int = 32,
    ) -> Tuple[Optional[Tuple[str, str, str]], Set[str], Dict[str, str]]:
        """Passively sniff L2 traffic while polling Smart IP fallback and candidate subnets."""
        deadline = time.monotonic() + max_seconds
        extended_for_dhcp = False
        seen_macs: Set[str] = set()
        seen_ips: Dict[str, str] = {}

        while time.monotonic() < deadline:
            hit = self._probe_direct_candidates(
                eth_dev, wap_final_ip, gw_ip, hallspeak_ip, extra_ips=tuple(seen_ips.keys())
            )
            if hit:
                return hit, seen_macs, seen_ips

            obs = sniff_wire_activity(
                eth_dev,
                duration=3.5,
                ignore_ips=(hallspeak_ip, gw_ip),
            )
            seen_macs |= obs.peer_macs
            for ip_addr, mac in {**obs.arp_probe_ips, **obs.observed_ips}.items():
                if ip_addr not in seen_ips:
                    seen_ips[ip_addr] = mac
                    print(f"==> Detected Layer-2 traffic from {mac} using IP {ip_addr}; probing...")

            if obs.dhcp_discover_macs and not extended_for_dhcp:
                extended_for_dhcp = True
                mac_list = ", ".join(sorted(obs.dhcp_discover_macs))
                print(
                    f"==> Detected {self.driver_name} ({mac_list}) requesting DHCP (TP-Link Smart IP); "
                    f"waiting ~25s for fallback to {self.factory_ip}..."
                )
                deadline = max(deadline, time.monotonic() + 28.0)

        hit = self._probe_direct_candidates(
            eth_dev, wap_final_ip, gw_ip, hallspeak_ip, extra_ips=tuple(seen_ips.keys())
        )
        return hit, seen_macs, seen_ips

    def _run_guided_physical_reset(
        self,
        eth_dev: str,
        wap_final_ip: str,
        gw_ip: str,
        hallspeak_ip: str,
    ) -> Tuple[str, str, str]:
        """Guide the user step-by-step through a verified 8-10s hardware pinhole reset."""
        non_tty_msg = (
            f"Physical factory reset required on {self.driver_name}: power on, wait 45s until steady, "
            f"hold rear Reset pinhole 8-10s until all LEDs flash, wait 60s, and re-run."
        )
        while True:
            prompt_step(
                f"\nGuided Factory Reset - Step A: Confirm {self.driver_name} is fully booted\n"
                "  (Pressing Reset while the WAP is still booting is ignored by the firmware.)\n"
                f"  1. Keep {self.power_spec} power and the Ethernet cable plugged directly into the {self.driver_name} {self.lan_port_label} port.\n"
                "  2. Wait until the front Power LED is solid/steady (if you just turned it on, wait ~45 seconds).",
                "--> Press Enter once the WAP Power LED is steady (or 'q' to quit): ",
                non_interactive_error=non_tty_msg,
            )

            prompt_step(
                f"\nGuided Factory Reset - Step B: Hold rear Reset pinhole for a full 8-10 seconds\n"
                "  (Holding less than 8 seconds only reboots without wiping the old IP or password.)\n"
                f"  1. Insert a paperclip or pin into the recessed 'Reset' hole on the back of the {self.driver_name}.\n"
                "  2. Press and HOLD the internal button down continuously for 8 to 10 full seconds\n"
                "     until ALL front LEDs flash / turn off simultaneously, then release the pin immediately.",
                "--> Perform the 8-10s hold now, release when all LEDs flash, then press Enter (or 'q' to quit): ",
                non_interactive_error=non_tty_msg,
            )

            print(f"==> Monitoring {eth_dev} for WAP reboot and Smart IP fallback (up to 85s)...")
            saw_link_drop = not has_carrier(eth_dev)
            announced_drop = False
            announced_up = False
            announced_dhcp = False
            deadline = time.monotonic() + 85.0
            elapsed_start = time.monotonic()

            while time.monotonic() < deadline:
                carrier_now = has_carrier(eth_dev)
                if not carrier_now:
                    saw_link_drop = True
                    if not announced_drop:
                        announced_drop = True
                        print("==> [OK] Ethernet link dropped: confirmed WAP hardware reboot started.")
                    time.sleep(1.5)
                    continue

                if saw_link_drop and not announced_up:
                    announced_up = True
                    print(
                        f"==> [OK] Ethernet link is back up; waiting ~20-30s for Smart IP fallback to {self.factory_ip}..."
                    )

                # Wait at least 8s after user hits Enter if link hasn't dropped yet so we don't
                # accidentally match the pre-reset state before the WAP actually goes down.
                if not saw_link_drop and (time.monotonic() - elapsed_start) < 8.0:
                    time.sleep(1.0)
                    continue

                obs = sniff_wire_activity(
                    eth_dev, duration=2.0, ignore_ips=(hallspeak_ip, gw_ip)
                )
                if obs.dhcp_discover_macs and not announced_dhcp:
                    announced_dhcp = True
                    print(
                        f"==> [OK] WAP is awake and running Smart IP check; {self.factory_ip} will bind shortly..."
                    )

                extra = tuple({**obs.arp_probe_ips, **obs.observed_ips}.keys())
                hit = self._probe_direct_candidates(
                    eth_dev, wap_final_ip, gw_ip, hallspeak_ip, extra_ips=extra
                )
                if hit:
                    ip_found, state_found, via_label = hit
                    print(f"==> [OK] Detected {self.driver_name} at {ip_found} ({via_label}, {state_found}).")
                    return hit

            if not saw_link_drop:
                print(
                    f"\n[!] Ethernet link on {eth_dev} never dropped during the 85s wait.\n"
                    "    This usually means the pin did not depress the recessed Reset microswitch, "
                    "or was released before 8 seconds."
                )
            else:
                print(
                    f"\n[!] WAP rebooted on {eth_dev}, but did not answer HTTP within 85 seconds."
                )

            choice = prompt_choice(
                "How would you like to proceed?",
                [
                    ("1", "Wait another 35 seconds and re-scan"),
                    ("2", "Repeat the 8-10 second pinhole Reset step"),
                    ("q", "Quit setup"),
                ],
                default_key="1" if saw_link_drop else "2",
                non_interactive_error=non_tty_msg,
            )
            if choice == "q":
                raise RuntimeError("Setup cancelled by user.")
            if choice == "1":
                hit, _, _ = self._listen_and_locate(
                    eth_dev, wap_final_ip, gw_ip, hallspeak_ip, max_seconds=35
                )
                if hit:
                    return hit

    def _locate_wap(
        self,
        eth_dev: str,
        wap_final_ip: str,
        gw_ip: str,
        hallspeak_ip: str,
    ) -> Tuple[str, str, bool]:
        """Locate the WAP automatically, falling back to interactive step-by-step recovery."""
        used_direct_cable = False

        if not has_carrier(eth_dev):
            for _ in range(6):
                if has_carrier(eth_dev):
                    break
                time.sleep(1)
        if not has_carrier(eth_dev):
            used_direct_cable = self._guided_link_recovery(eth_dev)

        print(
            f"==> Scanning {eth_dev} for {self.driver_name} ({wap_final_ip}, {self.factory_ip}, and router DHCP pool)..."
        )
        hit = self._probe_direct_candidates(eth_dev, wap_final_ip, gw_ip, hallspeak_ip)
        if hit:
            ip_found, state_found, via_label = hit
            print(f"==> Found {self.driver_name} on {via_label}: {ip_found} ({state_found})")
            return ip_found, state_found, used_direct_cable

        print(
            f"==> Waiting up to 30s on {eth_dev} for WAP boot, Smart IP fallback, or Layer-2 ARP/DHCP traffic..."
        )
        hit, seen_macs, seen_ips = self._listen_and_locate(
            eth_dev, wap_final_ip, gw_ip, hallspeak_ip, max_seconds=30
        )
        if hit:
            ip_found, state_found, via_label = hit
            print(f"==> Found {self.driver_name} on {via_label}: {ip_found} ({state_found})")
            return ip_found, state_found, used_direct_cable

        mac_diag = (
            f"Layer-2 peer MACs seen on {eth_dev}: {', '.join(sorted(seen_macs))}"
            if seen_macs
            else f"Zero Layer-2 packets received from any peer on {eth_dev}"
        )
        ip_diag = (
            f"; non-WAP IPs seen: {', '.join(sorted(seen_ips.keys()))}" if seen_ips else ""
        )
        non_tty_err = (
            f"Could not locate {self.driver_name} on {eth_dev} ({wap_final_ip}, {self.factory_ip}, or router DHCP pool). "
            f"{mac_diag}{ip_diag}. Run interactively in a terminal for step-by-step guided recovery."
        )
        if not sys.stdin.isatty():
            raise RuntimeError(non_tty_err)

        print(
            f"\n[Diagnosis] Automatic scan did not find a responding {self.driver_name}.\n"
            f"  - {mac_diag}{ip_diag}\n"
            "  - If plugged through the Ethernet switch, the link light only shows the switch is powered."
        )

        if not used_direct_cable:
            prompt_step(
                f"\nGuided Recovery - Step 1: Isolate direct cable to the {self.driver_name}\n"
                f"  1. Confirm the {self.driver_name} {self.power_spec} cable is plugged in and its Power LED is ON\n"
                "     (press the rear ON/OFF button next to the power jack if all LEDs are dark).\n"
                f"  2. Unplug the Ethernet cable from any switch/router and connect it DIRECTLY\n"
                f"     from this laptop ({eth_dev}) into the {self.driver_name} {self.lan_port_label} port.",
                "--> Do this now, then press Enter to test the direct cable connection (or 'q' to quit): ",
                non_interactive_error=non_tty_err,
            )
            used_direct_cable = True
            if not has_carrier(eth_dev):
                for _ in range(8):
                    if has_carrier(eth_dev):
                        break
                    time.sleep(1)
            if not has_carrier(eth_dev):
                self._guided_link_recovery(eth_dev)

            print(
                f"==> Direct link active on {eth_dev}; probing WAP and listening for Smart IP / ARP (up to 30s)..."
            )
            hit, seen_macs, seen_ips = self._listen_and_locate(
                eth_dev, wap_final_ip, gw_ip, hallspeak_ip, max_seconds=30
            )
            if hit:
                ip_found, state_found, via_label = hit
                print(f"==> [OK] Found {self.driver_name} on {via_label}: {ip_found} ({state_found})")
                return ip_found, state_found, used_direct_cable

            print(
                f"\n[Diagnosis] Direct link to {self.driver_name} is up, "
                "but the WAP is silent or holding an unreachable configuration."
            )

        ip_found, state_found, _ = self._run_guided_physical_reset(
            eth_dev, wap_final_ip, gw_ip, hallspeak_ip
        )
        return ip_found, state_found, True

    def _guided_browser_fallback(
        self,
        eth_dev: str,
        active_ip: str,
        *,
        wap_final_ip: str,
        gw_ip: str,
        hallspeak_ip: str,
        ssid: str,
        channel: int,
        htmode: str,
        txpower: str,
        isolate: bool,
    ) -> None:
        """Step-by-step interactive browser walkthrough for manual mode or newer web stacks."""
        ensure_target_route(eth_dev, active_ip)
        iso_word = "ON (Enable)" if isolate else "OFF (Disable)"
        print(
            f"\n==> Guided Browser Setup at http://{active_ip}\n"
            f"    Temporary setup route is active on {eth_dev}."
        )

        prompt_step(
            f"\nBrowser Step 1 of 3: Log in & set Access Point mode\n"
            f"  1. Open http://{active_ip} in Firefox on this laptop.\n"
            "  2. Create or enter the WAP admin password (8-32 ASCII characters, no spaces).\n"
            "  3. Ensure Operation Mode is set to 'Access Point' (save/reboot if prompted).",
            "--> Complete Step 1 in the browser, then press Enter here (or 'q' to quit): ",
        )

        prompt_step(
            f"\nBrowser Step 2 of 3: Configure 5 GHz Hall Wi-Fi & disable extras\n"
            "  1. Turn 2.4 GHz Wireless OFF (and Smart Connect OFF if shown).\n"
            f"  2. Turn 5 GHz Wireless ON: SSID = {ssid!r}, Security = WPA2-PSK (AES),\n"
            f"     Channel = {channel}, Channel Width = {htmode} MHz, Transmit Power = {txpower}.\n"
            f"  3. Turn WPS OFF, Guest Network OFF, Captive Portal OFF, and set AP Isolation = {iso_word}.\n"
            "  4. Click Save.",
            "--> Complete Step 2 in the browser, then press Enter here (or 'q' to quit): ",
        )

        prompt_step(
            f"\nBrowser Step 3 of 3: Disable WAP DHCP server & set Static IP {wap_final_ip}\n"
            "  1. Open Network / LAN Settings (and DHCP Server if separate): set DHCP Server = OFF.\n"
            f"  2. Select Static IP: IP Address = {wap_final_ip}, Subnet Mask = 255.255.255.0,\n"
            f"     Default Gateway = {gw_ip}.\n"
            "  3. Click Save and confirm reboot/reload.",
            f"--> Click Save in the browser so the WAP moves to {wap_final_ip}, then press Enter: ",
        )

        cleanup_target_routes(eth_dev, hallspeak_ip)
        ensure_kit_ip(eth_dev, hallspeak_ip)
        print(f"==> Waiting for {self.driver_name} to answer at http://{wap_final_ip} (up to 60s)...")
        if not wait_for_ping(eth_dev, wap_final_ip, attempts=60, interval=1.0):
            raise RuntimeError(
                f"WAP did not answer ping at {wap_final_ip} within 60s after browser save."
            )
        for _ in range(15):
            if _http_port_listening(eth_dev, wap_final_ip):
                print(f"==> [OK] Verified {self.driver_name} reachable over HTTP at http://{wap_final_ip}.")
                return
            time.sleep(2)
        raise RuntimeError(f"WAP answered ping at {wap_final_ip}, but HTTP :80 did not respond.")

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
            cleanup_target_routes(eth_dev, hallspeak_ip)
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

        if browser_mode and not sys.stdin.isatty():
            subprocess.run(["ip", "link", "set", eth_dev, "up"], check=True)
            ensure_target_route(eth_dev, self.factory_ip)
            print(f"==> Added temporary setup route for {self.factory_ip} on {eth_dev}.")
            manual_url = f"http://{wap_final_ip}" if ping_host(eth_dev, wap_final_ip) else f"http://{self.factory_ip}"
            print(
                f"Open {manual_url} in a browser, configure Static IP {wap_final_ip}, "
                "then run: sudo ./configure-wap.py --done"
            )
            return

        subprocess.run(["ip", "link", "set", eth_dev, "up"], check=True)
        tmp_dir = Path(tempfile.mkdtemp(prefix="wa1201-fw-"))

        try:
            with nm_unmanaged_guard(eth_dev, hallspeak_ip):
                used_direct_cable = False
                if target_ip:
                    active_ip = target_ip
                    ensure_target_route(eth_dev, active_ip)
                    api_state = self._wait_for_api(eth_dev, active_ip, max_tries=20)
                else:
                    active_ip, api_state, used_direct_cable = self._locate_wap(
                        eth_dev, wap_final_ip, gw_ip, hallspeak_ip
                    )
                    if api_state == "unknown":
                        api_state = self._wait_for_api(eth_dev, active_ip, max_tries=15)

                if browser_mode:
                    self._guided_browser_fallback(
                        eth_dev,
                        active_ip,
                        wap_final_ip=wap_final_ip,
                        gw_ip=gw_ip,
                        hallspeak_ip=hallspeak_ip,
                        ssid=ssid,
                        channel=channel,
                        htmode=htmode,
                        txpower=txpower,
                        isolate=isolate,
                    )
                    return

                if api_state == "web:unknown":
                    if not sys.stdin.isatty():
                        raise RuntimeError(
                            f"HTTP UI at http://{active_ip} uses a firmware web stack not supported headlessly; "
                            "re-run interactively or pass --browser."
                        )
                    print(
                        f"\n[Note] {self.driver_name} web UI is live at http://{active_ip}, "
                        "but uses a newer firmware web stack not scriptable via LuCI/TDDP.\n"
                        "Switching to step-by-step guided browser setup."
                    )
                    self._guided_browser_fallback(
                        eth_dev,
                        active_ip,
                        wap_final_ip=wap_final_ip,
                        gw_ip=gw_ip,
                        hallspeak_ip=hallspeak_ip,
                        ssid=ssid,
                        channel=channel,
                        htmode=htmode,
                        txpower=txpower,
                        isolate=isolate,
                    )
                    return

                if api_state == "unknown":
                    raise RuntimeError(
                        f"{active_ip} answered on {eth_dev}, but no supported {self.driver_name} HTTP API responded."
                    )

                started_uninitialized = False
                backend: Any = None
                info: Dict[str, Any] = {}

                while True:
                    ensure_target_route(eth_dev, active_ip)
                    ping_host(eth_dev, active_ip, count=1, timeout=1)

                    if api_state.endswith(":uninitialized"):
                        started_uninitialized = True
                        if reset:
                            print("==> WAP is already in factory-fresh state; skipping redundant reset.")
                        current_pass, new_pass = self._complete_oobe(eth_dev, active_ip, api_state, new_pass)
                    else:
                        if not current_pass and sys.stdin.isatty():
                            try:
                                entered = getpass.getpass(
                                    f"Enter current WAP admin password for http://{active_ip} "
                                    "(or press Enter if unknown to run guided pinhole reset): "
                                )
                            except EOFError as exc:
                                raise RuntimeError("Password input aborted.") from exc
                            if not entered:
                                active_ip, api_state, _ = self._run_guided_physical_reset(
                                    eth_dev, wap_final_ip, gw_ip, hallspeak_ip
                                )
                                used_direct_cable = True
                                if api_state in ("unknown", "web:unknown"):
                                    api_state = self._wait_for_api(eth_dev, active_ip, max_tries=20)
                                continue
                            current_pass = entered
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
                                allow_spaces=False,
                                env_hint="WAP_PASSWORD",
                            )
                        elif not new_pass and 8 <= len(current_pass) <= 32:
                            new_pass = current_pass

                    print(f"==> Authenticating to {self.driver_name} HTTP API at {active_ip}...")
                    try:
                        backend, _ = connect_backend(active_ip, port=80, interface=eth_dev)
                        backend.login(current_pass)
                        info = backend.get_info()
                        break
                    except WapAuthError as exc:
                        if not sys.stdin.isatty():
                            raise RuntimeError(
                                f"Authentication to http://{active_ip} failed ({exc}). "
                                "Hold the rear Reset pinhole for 8-10s while powered on, wait 60s, and re-run."
                            ) from exc

                        print(
                            f"\n[!] Login rejected by http://{active_ip} ({exc}).\n"
                            "    This unit already has a saved admin password (either from an earlier run, or\n"
                            "    because a pinhole press shorter than 8 seconds rebooted without wiping NVRAM)."
                        )
                        choice = prompt_choice(
                            "Choose how to recover:",
                            [
                                ("1", "Re-enter the current WAP admin password"),
                                ("2", "Walk me step-by-step through a verified physical factory reset now"),
                                ("q", "Quit setup"),
                            ],
                            default_key="1",
                        )
                        if choice == "q":
                            raise RuntimeError("Setup cancelled by user.") from exc
                        current_pass = ""
                        if choice == "2":
                            active_ip, api_state, _ = self._run_guided_physical_reset(
                                eth_dev, wap_final_ip, gw_ip, hallspeak_ip
                            )
                            used_direct_cable = True
                            if api_state in ("unknown", "web:unknown"):
                                api_state = self._wait_for_api(eth_dev, active_ip, max_tries=20)

                if reset and not started_uninitialized:
                    print(f"==> Triggering programmatic factory reset on {active_ip}...")
                    backend.factory_reset()
                    time.sleep(15)
                    active_ip, current_pass, new_pass = self._wait_reboot_and_reacquire(
                        eth_dev,
                        self.factory_ip,
                        "",
                        current_pass,
                        new_pass,
                        hallspeak_ip=hallspeak_ip,
                        router_ip=gw_ip,
                        wap_final_ip=wap_final_ip,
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
                        ensure_target_route(eth_dev, active_ip)
                        backend, _ = connect_backend(active_ip, port=80, interface=eth_dev)
                        backend.login(current_pass)
                        backend.flash_firmware(fw_bin_to_flash)
                        time.sleep(25)
                        active_ip, current_pass, new_pass = self._wait_reboot_and_reacquire(
                            eth_dev,
                            active_ip,
                            self.factory_ip,
                            current_pass,
                            new_pass,
                            hallspeak_ip=hallspeak_ip,
                            router_ip=gw_ip,
                            wap_final_ip=wap_final_ip,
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
                ensure_target_route(eth_dev, active_ip)
                backend, _ = connect_backend(active_ip, port=80, interface=eth_dev)
                backend.login(current_pass)
                cfg_res = backend.configure(cfg_payload)

                if cfg_res.get("mode_switched"):
                    print("==> Switched Operation Mode to Access Point; waiting for WAP to reload...")
                    time.sleep(12)
                    active_ip, current_pass, new_pass = self._wait_reboot_and_reacquire(
                        eth_dev,
                        active_ip,
                        self.factory_ip,
                        current_pass,
                        new_pass,
                        hallspeak_ip=hallspeak_ip,
                        router_ip=gw_ip,
                        wap_final_ip=wap_final_ip,
                    )
                    print(f"==> Applying wireless, isolation, DHCP, and static IP settings on {active_ip}...")
                    ensure_target_route(eth_dev, active_ip)
                    backend, _ = connect_backend(active_ip, port=80, interface=eth_dev)
                    backend.login(current_pass)
                    backend.configure(cfg_payload)

                cleanup_target_routes(eth_dev, hallspeak_ip)
                ensure_kit_ip(eth_dev, hallspeak_ip)

                print(f"==> Waiting for {self.driver_name} to answer at {wap_final_ip}...")
                reached_final = False
                for _ in range(60):
                    ensure_kit_ip(eth_dev, hallspeak_ip)
                    if ping_host(eth_dev, wap_final_ip, count=1, timeout=1) or _tcp_port_open(
                        eth_dev, wap_final_ip, 80, timeout=0.5
                    ):
                        reached_final = True
                        break
                    time.sleep(1.0)
                if not reached_final:
                    raise RuntimeError(
                        f"WAP did not answer at {wap_final_ip} within 60s (power-cycle the WAP and re-run to verify)."
                    )

                if self._wait_for_api(eth_dev, wap_final_ip, max_tries=25) in ("unknown", "web:unknown"):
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

                if used_direct_cable and sys.stdin.isatty():
                    reply = prompt_step(
                        f"\n[OK] Direct configuration verified at {wap_final_ip}.\n"
                        "If cabling the full kit switch now:\n"
                        "  1. Plug this laptop back into Switch Port 2 (Laptop).\n"
                        f"  2. Plug the {self.driver_name} {self.lan_port_label} port into Switch Port 3 (WAP).",
                        "--> Reconnect to the switch and press Enter to verify, or type 's' + Enter to finish now: ",
                    )
                    if reply.lower() not in ("s", "skip"):
                        print(f"==> Verifying {wap_final_ip} through the Ethernet switch...")
                        if wait_for_ping(eth_dev, wap_final_ip, attempts=20, interval=1.0):
                            print(f"==> [OK] {self.driver_name} reachable through switch at {wap_final_ip}.")
                        else:
                            print(
                                f"Note: {wap_final_ip} did not reply yet on {eth_dev}; check Switch power and Ports 2 & 3.",
                                file=sys.stderr,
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
                cleanup_target_routes(eth_dev, hallspeak_ip)
            shutil.rmtree(tmp_dir, ignore_errors=True)
