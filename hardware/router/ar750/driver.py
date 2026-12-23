"""GL.iNet GL-AR750 OpenWrt router hardware driver."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional, Tuple

from hardware.base import (
    BoundHTTPConnection,
    CheckItem,
    RouterDriver,
    detect_ethernet_device,
    ensure_kit_ip,
    has_carrier,
    install_signal_handlers,
    list_ipv4_cidrs,
    ping_host,
    prompt_existing_secret,
    prompt_new_secret,
    strip_subnet_ips,
    temporary_subnet,
    wait_for_ping,
)

FW_API_URL = "https://firmware-api.gl-inet.com/cloud-api/model/info?model=ar750"
CACHE_DIR = Path("/var/cache/hallspeak/ar750")


def _http_request(
    eth_dev: str,
    ip: str,
    method: str,
    path: str,
    *,
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 4.0,
) -> Tuple[int, str]:
    conn = BoundHTTPConnection(ip, 80, timeout=timeout, interface=eth_dev)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8", errors="replace")
    finally:
        conn.close()


def _probe_oobe_state(eth_dev: str, ip: str, timeout: float = 2.5) -> str:
    rpc_payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "call",
            "params": ["", "ui", "check_initialized", {}],
        }
    ).encode("utf-8")
    try:
        status, raw = _http_request(
            eth_dev,
            ip,
            "POST",
            "/rpc",
            body=rpc_payload,
            headers={"glinet": "1", "Content-Type": "application/json"},
            timeout=timeout,
        )
        if 200 <= status < 300 and raw.strip():
            res = json.loads(raw).get("result")
            if isinstance(res, dict):
                if res.get("initialized") is False or res.get("inited") in (False, 0, "0"):
                    return "uninitialized_v4"
                return "initialized"
    except Exception:
        pass

    try:
        status, raw = _http_request(eth_dev, ip, "GET", "/cgi-bin/api/router/hello", timeout=timeout)
        if 200 <= status < 300 and raw.strip():
            data = json.loads(raw)
            if isinstance(data, dict) and ("configured" in data or "inited" in data):
                val = data.get("configured", data.get("inited"))
                return "uninitialized_v3" if val in (False, 0, "0", "false") else "initialized"
    except Exception:
        pass

    return "unknown"


def _probe_dns_ms(ip: str, timeout: float = 0.4) -> Optional[int]:
    query = struct.pack(">HHHHHH", 0x4853, 0x0100, 1, 0, 0, 0)
    for label in (b"probe", b"hallspeak", b"invalid"):
        query += bytes([len(label)]) + label
    query += b"\x00" + struct.pack(">HH", 1, 1)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    t0 = time.monotonic()
    try:
        sock.sendto(query, (ip, 53))
        data, _ = sock.recvfrom(512)
        return int((time.monotonic() - t0) * 1000) if len(data) >= 4 else None
    except OSError:
        return None
    finally:
        sock.close()


def _probe_tcp_open(ip: str, port: int, timeout: float = 0.5) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((ip, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _version_is_older(current: str, candidate: str) -> bool:
    if not current or current == "unknown":
        return True
    if shutil.which("dpkg"):
        proc = subprocess.run(
            ["dpkg", "--compare-versions", current.lstrip("vV"), "lt", candidate.lstrip("vV")],
            check=False,
        )
        return proc.returncode == 0
    cur_nums = tuple(int(p) for p in re.findall(r"\d+", current.lstrip("vV")))
    cand_nums = tuple(int(p) for p in re.findall(r"\d+", candidate.lstrip("vV")))
    return cur_nums < cand_nums


class Ar750RouterDriver(RouterDriver):
    driver_id: ClassVar[str] = "ar750"
    driver_name: ClassVar[str] = "GL.iNet GL-AR750"
    factory_ip: ClassVar[str] = "192.168.8.1"
    factory_setup_cidr: ClassVar[str] = "192.168.8.100/24"
    lan_port_label: ClassVar[str] = "LAN1"
    power_spec: ClassVar[str] = "5V / 2A Micro-USB"

    def check(self) -> List[CheckItem]:
        router_final_ip = os.environ.get("ROUTER_FINAL_IP", "10.10.10.1")
        eth_dev = detect_ethernet_device()
        if not eth_dev:
            return [CheckItem("FAIL", "Ethernet interface", "No wired Ethernet port detected on laptop")]

        results: List[CheckItem] = []
        carrier = has_carrier(eth_dev)

        if carrier and ping_host(eth_dev, router_final_ip, count=1, timeout=1):
            results.append(CheckItem("OK", "Router static IP", f"Reachable at {router_final_ip} on {eth_dev}"))

            oobe = _probe_oobe_state(eth_dev, router_final_ip)
            if oobe == "initialized":
                results.append(CheckItem("OK", "Admin initialization", f"Initialized on {router_final_ip}"))
            elif oobe.startswith("uninitialized_"):
                results.append(
                    CheckItem("FAIL", "Admin initialization", f"Uninitialized ({oobe}) at {router_final_ip}", True)
                )

            dns_ms = _probe_dns_ms(router_final_ip)
            if dns_ms is not None:
                results.append(
                    CheckItem(
                        "OK",
                        "Offline DNS (dnsmasq)",
                        f"Answered on {router_final_ip}:53 in {dns_ms} ms (no-resolv active)",
                    )
                )
            else:
                results.append(
                    CheckItem(
                        "FAIL",
                        "Offline DNS (dnsmasq)",
                        f"No fast DNS reply from {router_final_ip}:53 (run router fix)",
                        True,
                    )
                )

            if _probe_tcp_open(router_final_ip, 22):
                results.append(CheckItem("OK", "SSH management", f"Dropbear listening on {router_final_ip}:22"))
            else:
                results.append(CheckItem("WARN", "SSH management", f"Port 22 not open on {router_final_ip}", True))
        else:
            found_factory = False
            factory_oobe = "unknown"
            if os.geteuid() == 0 and carrier:
                with temporary_subnet(eth_dev, self.factory_setup_cidr):
                    if ping_host(eth_dev, self.factory_ip, count=1, timeout=1):
                        found_factory = True
                        factory_oobe = _probe_oobe_state(eth_dev, self.factory_ip)

            if found_factory:
                results.append(
                    CheckItem(
                        "FAIL",
                        "Router configuration",
                        f"Factory {self.driver_name} detected at {self.factory_ip} ({factory_oobe}); ready for setup -> {router_final_ip}",
                        True,
                    )
                )
            elif not carrier:
                results.append(
                    CheckItem(
                        "WARN",
                        "Router reachability",
                        f"Ethernet cable unplugged on {eth_dev} (cannot probe {router_final_ip})",
                    )
                )
            else:
                results.append(
                    CheckItem(
                        "WARN",
                        "Router reachability",
                        f"No reply at {router_final_ip} or factory {self.factory_ip} on {eth_dev} (plug {self.lan_port_label} into laptop or switch Port 1)",
                    )
                )

        if shutil.which("nmcli"):
            radio = subprocess.run(["nmcli", "radio", "wifi"], capture_output=True, text=True, check=False)
            if radio.stdout.strip() == "enabled":
                scan = subprocess.run(
                    ["nmcli", "-t", "-f", "SSID", "dev", "wifi", "list", "--rescan", "no"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if any(line.upper().startswith("GL-AR750") for line in scan.stdout.splitlines()):
                    results.append(
                        CheckItem(
                            "FAIL",
                            "Router Wi-Fi radios",
                            "Default GL-AR750-* SSID is broadcasting on air (must be disabled)",
                            True,
                        )
                    )

        return results

    @staticmethod
    def _wait_for_oobe_api(eth_dev: str, ip: str, attempts: int = 25) -> str:
        for _ in range(attempts):
            state = _probe_oobe_state(eth_dev, ip, timeout=4.0)
            if state != "unknown":
                return state
            time.sleep(2)
        return "unknown"

    def _complete_oobe_headless(
        self,
        eth_dev: str,
        ip: str,
        state: str,
        new_pass: str,
    ) -> Tuple[str, str]:
        print(f"==> Router at {ip} is factory-fresh ({state}); initializing language (en) and admin password...")
        chosen_pass = prompt_new_secret(
            "router admin password",
            preset=new_pass,
            min_len=8,
            max_len=128,
            ascii_only=True,
            env_hint="ROUTER_PASSWORD",
        )

        if state == "uninitialized_v4":
            payload = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "call",
                    "params": [
                        "",
                        "ui",
                        "init",
                        {
                            "lang": "en",
                            "username": "root",
                            "password": chosen_pass,
                            "security_rule": 0,
                        },
                    ],
                }
            ).encode("utf-8")
            ok = False
            resp_text = ""
            try:
                status, resp_text = _http_request(
                    eth_dev,
                    ip,
                    "POST",
                    "/rpc",
                    body=payload,
                    headers={"glinet": "1", "Content-Type": "application/json"},
                    timeout=10.0,
                )
                if 200 <= status < 300 and resp_text.strip():
                    parsed = json.loads(resp_text)
                    res = parsed.get("result")
                    if "error" not in parsed and (
                        res is None or (isinstance(res, dict) and res.get("err_code", 0) == 0)
                    ):
                        ok = True
            except Exception:
                pass

            if not ok:
                print(
                    f"    HTTP /rpc init returned {resp_text or 'empty'!r}; retrying localhost /rpc over empty-password SSH..."
                )
                self.run_bash_helper("ops.sh", ["init-rpc-ssh", ip], input_bytes=payload, check=True)
        elif state == "uninitialized_v3":
            try:
                _http_request(
                    eth_dev,
                    ip,
                    "POST",
                    "/cgi-bin/api/router/language/set",
                    body=b"language=EN",
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    timeout=5.0,
                )
            except Exception:
                pass

            form_body = urllib.parse.urlencode({"newpwd": chosen_pass}).encode("utf-8")
            _, resp3 = _http_request(
                eth_dev,
                ip,
                "POST",
                "/cgi-bin/api/router/initpwd",
                body=form_body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=10.0,
            )
            parsed3: Dict[str, Any] = {}
            try:
                parsed3 = json.loads(resp3)
            except Exception:
                pass
            if not (parsed3.get("code") == 0 or parsed3.get("token")):
                raise RuntimeError(f"Failed to set initial password on 3.x API: {resp3}")

        time.sleep(3)
        return chosen_pass, chosen_pass

    def _read_router_info(self, ip: str, password: str) -> Tuple[str, str]:
        proc = self.run_bash_helper(
            "ops.sh",
            ["read-info", ip],
            env={"AR750_PASSWORD": password},
            check=False,
            capture_output=True,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RuntimeError(
                f"SSH authentication to root@{ip} failed (wrong password or SSH disabled).\n"
                "If locked out, hold the physical Reset button for ~10s while booted, then re-run."
            )
        parts = proc.stdout.strip().splitlines()[-1].split("\t", 1)
        return (parts[0] if parts else "unknown", parts[1] if len(parts) > 1 else "unknown")

    def _wait_for_reboot_and_reinit(
        self,
        eth_dev: str,
        ip: str,
        current_pass: str,
        new_pass: str,
    ) -> Tuple[str, str]:
        print(f"==> Waiting for {self.driver_name} to boot back up at {ip}...")
        if not wait_for_ping(eth_dev, ip, attempts=90, interval=2.0):
            raise RuntimeError(f"Router did not respond at {ip} within 3 minutes.")

        post_state = self._wait_for_oobe_api(eth_dev, ip, attempts=25)
        if post_state in ("uninitialized_v4", "uninitialized_v3"):
            return self._complete_oobe_headless(eth_dev, ip, post_state, new_pass)
        time.sleep(5)
        return current_pass, new_pass

    def _resolve_firmware(self, custom_fw: Optional[str]) -> Optional[Tuple[str, Path, str]]:
        if custom_fw:
            fw_path = Path(custom_fw)
            if not fw_path.is_file():
                raise FileNotFoundError(f"Firmware file not found: {custom_fw}")
            return ("custom", fw_path, _sha256_file(fw_path))

        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        latest_tsv = CACHE_DIR / "latest.tsv"

        try:
            req = urllib.request.Request(FW_API_URL, headers={"User-Agent": "Hallspeak-Kit/0.2"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("info", []):
                if item.get("model") == "ar750" and item.get("stage") == "RELEASE":
                    dl = (item.get("download") or [{}])[0]
                    if dl.get("link") and dl.get("sha256") and dl.get("name"):
                        latest_tsv.write_text(
                            "\t".join([item["version"], dl["name"], dl["sha256"].lower(), dl["link"]]) + "\n",
                            encoding="utf-8",
                        )
                        break
        except Exception:
            pass

        if not latest_tsv.is_file() or not latest_tsv.stat().st_size:
            print(f"==> Laptop is offline and no cached {self.driver_name} firmware metadata found; skipping firmware check.")
            return None

        cols = latest_tsv.read_text(encoding="utf-8").strip().split("\t")
        if len(cols) < 4:
            return None
        fw_ver, fw_name, fw_sha256, fw_url = cols[0], cols[1], cols[2].lower(), cols[3]
        fw_file = CACHE_DIR / fw_name

        if fw_file.is_file():
            if _sha256_file(fw_file) == fw_sha256:
                return (fw_ver, fw_file, fw_sha256)
            fw_file.unlink(missing_ok=True)

        print(f"==> Downloading {self.driver_name} firmware {fw_ver} onto laptop via Wi-Fi...")
        tmp_dl = fw_file.with_suffix(fw_file.suffix + ".part")
        try:
            req = urllib.request.Request(fw_url, headers={"User-Agent": "Hallspeak-Kit/0.2"})
            with urllib.request.urlopen(req, timeout=30) as resp, tmp_dl.open("wb") as out_fp:
                shutil.copyfileobj(resp, out_fp)
            got_sha = _sha256_file(tmp_dl)
            if got_sha != fw_sha256:
                tmp_dl.unlink(missing_ok=True)
                raise RuntimeError(f"SHA-256 mismatch on downloaded firmware (expected {fw_sha256}, got {got_sha}).")
            tmp_dl.replace(fw_file)
            return (fw_ver, fw_file, fw_sha256)
        except RuntimeError:
            raise
        except Exception:
            tmp_dl.unlink(missing_ok=True)
            print("==> Firmware download failed (offline?); continuing without firmware upgrade.")
            return None

    def configure(
        self,
        *,
        reset: bool = False,
        skip_update: bool = False,
        firmware_path: Optional[str] = None,
        target_ip: Optional[str] = None,
    ) -> None:
        install_signal_handlers()
        router_final_ip = os.environ.get("ROUTER_FINAL_IP", "10.10.10.1")
        hallspeak_ip = os.environ.get("HALLSPEAK_IP", "10.10.10.10")

        current_pass = (
            os.environ.get("ROUTER_CURRENT_PASSWORD")
            or os.environ.get("AR750_CURRENT_PASSWORD")
            or os.environ.get("ROUTER_PASSWORD")
            or os.environ.get("AR750_PASSWORD")
            or ""
        )
        new_pass = os.environ.get("ROUTER_PASSWORD") or os.environ.get("AR750_PASSWORD") or ""

        for cmd_name in ("ssh", "ip", "ping", "sha256sum"):
            if not shutil.which(cmd_name):
                raise RuntimeError(f"Required command {cmd_name!r} is not installed.")

        eth_dev = detect_ethernet_device()
        if not eth_dev:
            raise RuntimeError("Could not detect a wired Ethernet interface on this laptop.")

        subprocess.run(["ip", "link", "set", eth_dev, "up"], check=True)

        def ensure_temp_ip() -> None:
            if not any(c.startswith("192.168.8.") for c in list_ipv4_cidrs(eth_dev)):
                subprocess.run(["ip", "addr", "replace", self.factory_setup_cidr, "dev", eth_dev], check=True)

        try:
            active_ip = target_ip or ""
            if active_ip:
                if active_ip.startswith("192.168.8."):
                    ensure_temp_ip()
            else:
                print(f"==> Probing for {self.driver_name} on {eth_dev}...")
                if ping_host(eth_dev, router_final_ip, count=1, timeout=1):
                    active_ip = router_final_ip
                    print(f"Found router on kit IP: {active_ip}")
                else:
                    ensure_temp_ip()
                    if ping_host(eth_dev, self.factory_ip, count=2, timeout=1):
                        active_ip = self.factory_ip
                        print(f"Found factory-default router at: {active_ip}")
                    else:
                        raise RuntimeError(
                            f"No response from {router_final_ip} or {self.factory_ip} on {eth_dev}.\n"
                            f"Check that {self.driver_name} is powered on, booted (~1 min), and plugged into {self.lan_port_label} (not WAN)."
                        )

            started_uninitialized = False
            oobe_state = self._wait_for_oobe_api(eth_dev, active_ip, attempts=25)
            if oobe_state in ("uninitialized_v4", "uninitialized_v3"):
                started_uninitialized = True
                if reset:
                    print("==> Router is already in factory-fresh state; skipping redundant reset.")
                current_pass, new_pass = self._complete_oobe_headless(eth_dev, active_ip, oobe_state, new_pass)
            else:
                current_pass = prompt_existing_secret(
                    f"Enter current router admin password for root@{active_ip}: ",
                    current_pass,
                    "ROUTER_CURRENT_PASSWORD or ROUTER_PASSWORD",
                )
                if reset:
                    new_pass = prompt_new_secret(
                        "new router admin password after reset",
                        preset=new_pass,
                        keep_value=current_pass,
                        allow_keep=True,
                        min_len=8,
                        max_len=128,
                        ascii_only=True,
                        env_hint="ROUTER_PASSWORD",
                    )
                elif not new_pass and len(current_pass) >= 8:
                    new_pass = current_pass

            print(f"==> Connecting via SSH to root@{active_ip}...")
            board_name, current_ver = self._read_router_info(active_ip, current_pass)
            current_ver_clean = current_ver.lstrip("vV")
            print(f"==> Connected: board={board_name!r}, installed firmware={current_ver!r}")

            if "ar750s" in board_name or not (
                board_name in ("gl-ar750", "glinet,gl-ar750") or board_name.endswith("gl-ar750")
            ):
                raise RuntimeError(
                    f"Unexpected router board {board_name!r} (expected gl-ar750, not ar750s). Aborting."
                )

            reset_pending = reset and not started_uninitialized

            if not skip_update:
                resolved = self._resolve_firmware(firmware_path)
                if resolved is not None:
                    fw_ver, fw_file, fw_sha256 = resolved
                    if fw_ver != "custom" and not _version_is_older(current_ver_clean, fw_ver):
                        print(f"==> Firmware is already up to date ({current_ver}).")
                    else:
                        print(f"==> Upgrading {self.driver_name} firmware: {current_ver} -> {fw_ver}")
                        major_cur = current_ver_clean.split(".", 1)[0]
                        clean_flash = False
                        if reset_pending:
                            clean_flash = True
                            reset_pending = False
                            print("    Note: --reset active; flashing with 'sysupgrade -n' in one reboot.")
                        elif major_cur == "3" and fw_ver.lstrip("vV").startswith("4."):
                            clean_flash = True
                            new_pass = prompt_new_secret(
                                "router admin password for 4.x upgrade",
                                preset=new_pass,
                                keep_value=current_pass,
                                allow_keep=True,
                                min_len=8,
                                max_len=128,
                                ascii_only=True,
                                env_hint="ROUTER_PASSWORD",
                            )
                            print("    Note: 3.x -> 4.x major upgrade uses clean flash (sysupgrade -n).")

                        print(f"==> Streaming verified firmware image ({fw_file.name}) and flashing (~2-3 minutes)...")
                        self.run_bash_helper(
                            "ops.sh",
                            ["flash", active_ip, str(fw_file), fw_sha256, "1" if clean_flash else "0"],
                            env={"AR750_PASSWORD": current_pass},
                            check=True,
                        )

                        time.sleep(20)
                        if clean_flash:
                            active_ip = self.factory_ip
                            ensure_temp_ip()

                        current_pass, new_pass = self._wait_for_reboot_and_reinit(
                            eth_dev, active_ip, current_pass, new_pass
                        )
                        _, new_ver = self._read_router_info(active_ip, current_pass)
                        print(f"==> Router running firmware {new_ver}.")

            if reset_pending:
                print("==> Triggering programmatic factory reset (firstboot -y && reboot)...")
                self.run_bash_helper(
                    "ops.sh",
                    ["factory-reset", active_ip],
                    env={"AR750_PASSWORD": current_pass},
                    check=True,
                )
                time.sleep(15)
                active_ip = self.factory_ip
                ensure_temp_ip()
                current_pass, new_pass = self._wait_for_reboot_and_reinit(
                    eth_dev, active_ip, current_pass, new_pass
                )
                self._read_router_info(active_ip, current_pass)

            print("==> Applying Hallspeak OpenWrt UCI configuration...")
            self.run_bash_helper(
                "ops.sh",
                ["apply-uci", active_ip, router_final_ip],
                env={"AR750_PASSWORD": current_pass},
                check=True,
            )

            strip_subnet_ips(eth_dev, "192.168.8.")
            ensure_kit_ip(eth_dev, hallspeak_ip)

            print(f"==> Waiting for {self.driver_name} to answer at {router_final_ip}...")
            if not wait_for_ping(eth_dev, router_final_ip, attempts=25, interval=1.0):
                raise RuntimeError(
                    f"Router did not answer ping at {router_final_ip} within 25s (give it another 15s or power-cycle it)."
                )

            expected_prefix = router_final_ip.rsplit(".", 1)[0] + "."
            self.run_bash_helper(
                "ops.sh",
                ["verify-dnsmasq", router_final_ip, f"{expected_prefix}50"],
                env={"AR750_PASSWORD": current_pass},
                check=True,
            )

            print(
                f"\n{self.driver_name} initialized, updated, configured, and verified at {router_final_ip}.\n"
                "- Language ('en') & root admin password: set\n"
                "- 2.4 GHz & 5 GHz Wi-Fi, Repeater, toggle switch, Cloud/VPN/UPnP: disabled\n"
                "- Offline dnsmasq (no-resolv) & IPv6 disabled: verified\n"
                f"- LAN IP: {router_final_ip}/24 | DHCP: {expected_prefix}50-250 (2h lease) verified"
            )
        finally:
            if os.geteuid() == 0:
                strip_subnet_ips(eth_dev, "192.168.8.")
