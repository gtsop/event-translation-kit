"""Base classes and shared OS/network helpers for Hallspeak hardware drivers.

Each supported hardware model lives at ``hardware/<category>/<driver_id>/driver.py``
and subclasses ``LaptopDriver``, ``RouterDriver``, ``WapDriver``, or ``SwitchDriver``.
"""

from __future__ import annotations

import contextlib
import getpass
import http.client
import inspect
import ipaddress
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    ClassVar,
    Dict,
    Iterator,
    List,
    Literal,
    Mapping,
    Optional,
    Sequence,
    Set,
    Tuple,
)

if TYPE_CHECKING:
    from .registry import HardwareRegistry

SO_BINDTODEVICE = getattr(socket, "SO_BINDTODEVICE", 25)

CheckStatus = Literal["OK", "FAIL", "WARN", "INFO"]
HardwareCategory = Literal["laptop", "router", "wap", "switch"]

CATEGORIES: Tuple[HardwareCategory, ...] = ("laptop", "router", "wap", "switch")

CATEGORY_LABELS: Dict[str, str] = {
    "laptop": "Laptop",
    "router": "Router",
    "wap": "Wireless Access Point (WAP)",
    "switch": "Ethernet Switch",
}

CATEGORY_SHORT_LABELS: Dict[str, str] = {
    "laptop": "Laptop",
    "router": "Router",
    "wap": "WAP",
    "switch": "Switch",
}

_SIGNALS_INSTALLED = False


def install_signal_handlers() -> None:
    """Convert SIGTERM/SIGHUP into SystemExit so finally blocks always clean up."""
    global _SIGNALS_INSTALLED
    if _SIGNALS_INSTALLED:
        return

    def _handle_term(signum: int, _frame: Any) -> None:
        raise SystemExit(128 + signum)

    for sig_name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_term)
            except (OSError, ValueError):
                pass
    _SIGNALS_INSTALLED = True


@dataclass(frozen=True)
class CheckItem:
    status: CheckStatus
    name: str
    detail: str
    fixable: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "name": self.name,
            "detail": self.detail,
            "fixable": self.fixable,
        }


class BoundHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection optionally bound to a specific Linux network interface."""

    def __init__(
        self,
        host: str,
        port: int = 80,
        timeout: float = 10.0,
        interface: Optional[str] = None,
    ) -> None:
        super().__init__(host=host, port=port, timeout=timeout)
        self._interface = interface or ""

    def connect(self) -> None:
        last_err: Optional[OSError] = None
        for af, socktype, proto, _, sa in socket.getaddrinfo(
            self.host, self.port, socket.AF_INET, socket.SOCK_STREAM
        ):
            sock: Optional[socket.socket] = None
            try:
                sock = socket.socket(af, socktype, proto)
                sock.settimeout(self.timeout)
                if self._interface and os.geteuid() == 0:
                    try:
                        sock.setsockopt(
                            socket.SOL_SOCKET,
                            SO_BINDTODEVICE,
                            self._interface.encode("utf-8") + b"\x00",
                        )
                    except OSError:
                        pass
                sock.connect(sa)
                self.sock = sock
                return
            except OSError as exc:
                last_err = exc
                if sock is not None:
                    sock.close()
        raise OSError(f"Connection to {self.host}:{self.port} failed: {last_err}")


def write_text_if_changed(
    target: Path,
    content: str,
    *,
    mode: int = 0o644,
    preserve_inode: bool = False,
) -> bool:
    """Write ``content`` to ``target`` only if changed.

    When ``preserve_inode=True`` and ``target`` already exists, writes in-place so
    Docker single-file bind mounts see the updated content without container recreation.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        try:
            if target.read_text(encoding="utf-8") == content:
                os.chmod(target, mode)
                return False
        except OSError:
            pass
        if preserve_inode:
            target.write_text(content, encoding="utf-8")
            os.chmod(target, mode)
            return True

    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            fp.write(content)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return True


def read_kv_file(path: Path) -> Dict[str, str]:
    """Parse ``KEY=VALUE`` lines from a dotenv or state file."""
    if not path.is_file():
        return {}
    result: Dict[str, str] = {}
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            result[key.strip()] = val.strip().strip("\"'")
    except OSError:
        return {}
    return result


def update_kv_file(
    path: Path,
    updates: Mapping[str, str],
    *,
    mode: int = 0o644,
    preserve_inode: bool = False,
) -> bool:
    """Update or append multiple ``KEY=VALUE`` pairs while preserving comments and order."""
    if not updates:
        return False
    remaining = dict(updates)
    lines: List[str] = []
    if path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines():
            matched_key: Optional[str] = None
            for k in remaining:
                if raw.startswith(f"{k}="):
                    matched_key = k
                    break
            if matched_key is not None:
                lines.append(f"{matched_key}={remaining.pop(matched_key)}")
            else:
                lines.append(raw)
    for k, v in remaining.items():
        lines.append(f"{k}={v}")
    return write_text_if_changed(
        path,
        "\n".join(lines) + "\n",
        mode=mode,
        preserve_inode=preserve_inode,
    )


def dpkg_installed(pkg: str) -> bool:
    proc = subprocess.run(
        ["dpkg-query", "-W", "-f=${Status}", pkg],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "install ok installed"


def detect_ethernet_device() -> Optional[str]:
    """Return the primary wired Ethernet interface name (e.g. ``enp0s25``)."""
    try:
        proc = subprocess.run(
            ["nmcli", "-t", "-f", "DEVICE,TYPE", "device", "status"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split(":", 1)
                if len(parts) == 2 and parts[1].strip() == "ethernet" and parts[0].strip():
                    return parts[0].strip()
    except FileNotFoundError:
        pass

    try:
        proc = subprocess.run(
            ["ip", "-o", "link", "show"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                cols = line.split(": ")
                if len(cols) >= 2:
                    iface = cols[1].split("@", 1)[0].strip()
                    if re.match(r"^(en|eth)", iface):
                        return iface
    except FileNotFoundError:
        pass
    return None


def read_sysfs_net(eth_dev: str, attr: str, default: str = "") -> str:
    path = Path("/sys/class/net") / eth_dev / attr
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return default


def has_carrier(eth_dev: str) -> bool:
    return read_sysfs_net(eth_dev, "carrier", "0") == "1"


def list_ipv4_cidrs(eth_dev: str) -> List[str]:
    proc = subprocess.run(
        ["ip", "-4", "-o", "addr", "show", "dev", eth_dev],
        capture_output=True,
        text=True,
        check=False,
    )
    cidrs: List[str] = []
    for line in proc.stdout.splitlines():
        tokens = line.split()
        if "inet" in tokens:
            idx = tokens.index("inet")
            if idx + 1 < len(tokens):
                cidrs.append(tokens[idx + 1])
    return cidrs


def list_all_interface_ipv4() -> List[Tuple[str, str]]:
    """Return ``(iface, cidr)`` for all global/host IPv4 addresses on the system."""
    proc = subprocess.run(
        ["ip", "-4", "-o", "addr", "show"],
        capture_output=True,
        text=True,
        check=False,
    )
    entries: List[Tuple[str, str]] = []
    for line in proc.stdout.splitlines():
        tokens = line.split()
        if len(tokens) >= 4 and "inet" in tokens:
            iface = tokens[1].split("@", 1)[0]
            idx = tokens.index("inet")
            if idx + 1 < len(tokens):
                entries.append((iface, tokens[idx + 1]))
    return entries


def ping_host(eth_dev: str, host: str, *, count: int = 1, timeout: int = 1) -> bool:
    proc = subprocess.run(
        ["ping", "-I", eth_dev, "-c", str(count), "-W", str(timeout), host],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return proc.returncode == 0


def wait_for_ping(eth_dev: str, host: str, *, attempts: int, interval: float = 1.0) -> bool:
    for idx in range(attempts):
        if ping_host(eth_dev, host, count=1, timeout=1):
            return True
        if idx + 1 < attempts:
            time.sleep(interval)
    return False


def ensure_target_route(
    eth_dev: str,
    target_ip: str,
    *,
    preferred_host: int = 100,
) -> Optional[str]:
    """Ensure ``eth_dev`` can reach ``target_ip`` on L2 without breaking Wi-Fi subnets.

    If another interface (such as home Wi-Fi) already owns the same ``/24``, binds a
    non-conflicting ``/32`` address on ``eth_dev`` plus an explicit ``/32`` host route
    for ``target_ip`` so Wi-Fi routing stays intact.
    """
    if os.geteuid() != 0:
        return None
    addr_obj = ipaddress.IPv4Address(target_ip)
    octets = str(addr_obj).split(".")
    prefix = ".".join(octets[:3]) + "."
    target_last = int(octets[3])

    all_ifaces = list_all_interface_ipv4()
    eth_cidrs = [cidr for iface, cidr in all_ifaces if iface == eth_dev]
    for cidr in eth_cidrs:
        ip_part, _, mask_part = cidr.partition("/")
        if ip_part.startswith(prefix) and mask_part != "32":
            return cidr

    used_ips = {cidr.split("/", 1)[0] for _, cidr in all_ifaces}
    other_subnet_conflict = any(
        iface != eth_dev and cidr.startswith(prefix) and iface != "lo"
        for iface, cidr in all_ifaces
    )

    existing_32 = next(
        (cidr.split("/", 1)[0] for cidr in eth_cidrs if cidr.startswith(prefix) and cidr.endswith("/32")),
        None,
    )
    chosen_ip = existing_32
    if not chosen_ip:
        for host_num in (preferred_host, 249, 248, 247, 246, 222):
            if host_num == target_last:
                continue
            cand = f"{prefix}{host_num}"
            if cand not in used_ips and cand != target_ip:
                chosen_ip = cand
                break
    if not chosen_ip:
        return None

    if other_subnet_conflict:
        cidr_to_bind = f"{chosen_ip}/32"
        subprocess.run(
            ["ip", "addr", "replace", cidr_to_bind, "dev", eth_dev],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        subprocess.run(
            ["ip", "route", "replace", f"{target_ip}/32", "dev", eth_dev, "src", chosen_ip],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return cidr_to_bind

    cidr_to_bind = f"{chosen_ip}/24"
    subprocess.run(
        ["ip", "addr", "replace", cidr_to_bind, "dev", eth_dev],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return cidr_to_bind


def cleanup_target_routes(eth_dev: str, hallspeak_ip: str = "10.10.10.10") -> None:
    """Remove temporary ``/32`` host routes and non-kit setup IPs from ``eth_dev``."""
    if os.geteuid() != 0:
        return
    proc = subprocess.run(
        ["ip", "-4", "route", "show", "dev", eth_dev],
        capture_output=True,
        text=True,
        check=False,
    )
    kit_prefix = ".".join(hallspeak_ip.split(".")[:3]) + "."
    for line in proc.stdout.splitlines():
        tokens = line.split()
        if not tokens:
            continue
        dst = tokens[0]
        if "/" not in dst and re.match(r"^\d+\.\d+\.\d+\.\d+$", dst) and not dst.startswith(kit_prefix):
            subprocess.run(
                ["ip", "route", "del", f"{dst}/32", "dev", eth_dev],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
    strip_non_kit_ips(eth_dev, hallspeak_ip)


@contextlib.contextmanager
def nm_unmanaged_guard(eth_dev: str, hallspeak_ip: str = "10.10.10.10") -> Iterator[None]:
    """Temporarily pause NetworkManager control of ``eth_dev`` during link-bouncing setup.

    Prevents NetworkManager from flushing temporary setup IPs when the peer device
    reboots or when auto-DHCP times out, then restores management deterministically.
    """
    install_signal_handlers()
    was_managed = False
    if os.geteuid() == 0 and shutil.which("nmcli"):
        proc = subprocess.run(
            ["nmcli", "-t", "-f", "DEVICE,STATE", "device", "status"],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in proc.stdout.splitlines():
            dev, _, state = line.partition(":")
            if dev.strip() == eth_dev and state.strip() not in ("", "unmanaged", "unavailable"):
                was_managed = True
                break
            if dev.strip() == eth_dev and state.strip() == "unavailable":
                was_managed = True
                break
        if was_managed:
            subprocess.run(
                ["nmcli", "device", "set", eth_dev, "managed", "no"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            subprocess.run(["ip", "link", "set", eth_dev, "up"], check=False)
    try:
        yield
    finally:
        if was_managed and os.geteuid() == 0 and shutil.which("nmcli"):
            cleanup_target_routes(eth_dev, hallspeak_ip)
            subprocess.run(
                ["nmcli", "device", "set", eth_dev, "managed", "yes"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            subprocess.run(
                ["nmcli", "connection", "up", "hallspeak-lan"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            ensure_kit_ip(eth_dev, hallspeak_ip)


@dataclass
class WireObservation:
    """Passive Layer-2 observation captured directly from ``eth_dev``."""

    peer_macs: Set[str] = field(default_factory=set)
    dhcp_discover_macs: Set[str] = field(default_factory=set)
    observed_ips: Dict[str, str] = field(default_factory=dict)
    arp_probe_ips: Dict[str, str] = field(default_factory=dict)


def _valid_peer_ipv4(ip_str: str, ignore: Set[str]) -> bool:
    if ip_str in ignore or ip_str in ("0.0.0.0", "255.255.255.255"):
        return False
    try:
        addr = ipaddress.IPv4Address(ip_str)
    except ValueError:
        return False
    return not (addr.is_multicast or addr.is_loopback or addr.is_unspecified)


def sniff_wire_activity(
    eth_dev: str,
    *,
    duration: float = 3.0,
    ignore_ips: Sequence[str] = (),
) -> WireObservation:
    """Passively inspect Ethernet ARP, DHCP, and IPv4 packets on ``eth_dev``."""
    obs = WireObservation()
    if os.geteuid() != 0 or duration <= 0 or not hasattr(socket, "AF_PACKET"):
        return obs

    own_mac = read_sysfs_net(eth_dev, "address", "").lower()
    local_ips = {cidr.split("/", 1)[0] for _, cidr in list_all_interface_ipv4()}
    ignored = local_ips | set(ignore_ips)

    raw_sock: Optional[socket.socket] = None
    try:
        raw_sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0003))
        raw_sock.bind((eth_dev, 0))
        raw_sock.settimeout(0.25)
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            try:
                frame = raw_sock.recv(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if len(frame) < 14:
                continue
            src_mac = ":".join(f"{b:02x}" for b in frame[6:12])
            if not src_mac or src_mac == own_mac or src_mac == "ff:ff:ff:ff:ff:ff":
                continue
            eth_type = struct.unpack("!H", frame[12:14])[0]
            payload = frame[14:]
            if eth_type == 0x8100 and len(payload) >= 4:
                eth_type = struct.unpack("!H", payload[2:4])[0]
                payload = payload[4:]

            obs.peer_macs.add(src_mac)

            if eth_type == 0x0806 and len(payload) >= 28:
                htype, ptype, hlen, plen = struct.unpack("!HHBB", payload[:6])
                if htype == 1 and ptype == 0x0800 and hlen == 6 and plen == 4:
                    spa = socket.inet_ntoa(payload[14:18])
                    tpa = socket.inet_ntoa(payload[24:28])
                    if _valid_peer_ipv4(spa, ignored):
                        obs.observed_ips[spa] = src_mac
                    elif spa == "0.0.0.0" and _valid_peer_ipv4(tpa, ignored):
                        obs.arp_probe_ips[tpa] = src_mac
            elif eth_type == 0x0800 and len(payload) >= 20:
                ihl = (payload[0] & 0x0F) * 4
                if ihl < 20 or len(payload) < ihl:
                    continue
                proto = payload[9]
                src_ip = socket.inet_ntoa(payload[12:16])
                if _valid_peer_ipv4(src_ip, ignored):
                    obs.observed_ips[src_ip] = src_mac
                if proto == 17 and len(payload) >= ihl + 8:
                    sport, dport = struct.unpack("!HH", payload[ihl : ihl + 4])
                    if sport == 68 and dport == 67:
                        obs.dhcp_discover_macs.add(src_mac)
    except OSError:
        return obs
    finally:
        if raw_sock is not None:
            raw_sock.close()
    return obs


@contextlib.contextmanager
def temporary_subnet(
    eth_dev: str,
    setup_cidr: str,
    target_ip: Optional[str] = None,
) -> Iterator[bool]:
    """Bind ``setup_cidr`` (or a Wi-Fi-safe ``/32`` host route) temporarily on ``eth_dev``."""
    install_signal_handlers()
    ip_only = setup_cidr.split("/", 1)[0]
    prefix_three = ".".join(ip_only.split(".")[:3]) + "."
    already_present = any(
        c.startswith(prefix_three) and not c.endswith("/32") for c in list_ipv4_cidrs(eth_dev)
    )
    added_cidr = ""
    added_host_route = ""
    if not already_present and os.geteuid() == 0:
        if target_ip:
            res_cidr = ensure_target_route(eth_dev, target_ip)
            if res_cidr:
                added_cidr = res_cidr
                if res_cidr.endswith("/32"):
                    added_host_route = f"{target_ip}/32"
        else:
            other_conflict = any(
                iface != eth_dev and cidr.startswith(prefix_three) and iface != "lo"
                for iface, cidr in list_all_interface_ipv4()
            )
            if not other_conflict:
                subprocess.run(
                    ["ip", "addr", "replace", setup_cidr, "dev", eth_dev],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
                added_cidr = setup_cidr
    try:
        yield bool(added_cidr)
    finally:
        if added_host_route:
            subprocess.run(
                ["ip", "route", "del", added_host_route, "dev", eth_dev],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        if added_cidr:
            subprocess.run(
                ["ip", "addr", "del", added_cidr, "dev", eth_dev],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )


def strip_subnet_ips(eth_dev: str, prefix: str) -> None:
    for cidr in list_ipv4_cidrs(eth_dev):
        if cidr.startswith(prefix):
            subprocess.run(
                ["ip", "addr", "del", cidr, "dev", eth_dev],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )


def strip_non_kit_ips(eth_dev: str, hallspeak_ip: str = "10.10.10.10") -> None:
    keep_cidr = f"{hallspeak_ip}/24"
    for cidr in list_ipv4_cidrs(eth_dev):
        if cidr != keep_cidr:
            subprocess.run(
                ["ip", "addr", "del", cidr, "dev", eth_dev],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )


def ensure_kit_ip(eth_dev: str, hallspeak_ip: str = "10.10.10.10") -> None:
    keep_cidr = f"{hallspeak_ip}/24"
    if keep_cidr not in list_ipv4_cidrs(eth_dev):
        subprocess.run(["ip", "addr", "replace", keep_cidr, "dev", eth_dev], check=False)


def _is_printable_ascii(text: str, *, allow_spaces: bool = True) -> bool:
    low = 32 if allow_spaces else 33
    return all(low <= ord(ch) <= 126 for ch in text)


def prompt_step(
    instructions: str,
    prompt: str = "--> Do this now, then press Enter to continue (or 'q' to quit): ",
    *,
    non_interactive_error: str = "Interactive operator step required, but stdin is not a terminal.",
) -> str:
    """Print clear step-by-step instructions and wait for Enter (or 'q' to abort)."""
    if not sys.stdin.isatty():
        raise RuntimeError(non_interactive_error)
    if instructions:
        print(instructions)
    try:
        import termios

        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except Exception:
        pass
    try:
        reply = input(prompt).strip()
    except EOFError as exc:
        raise RuntimeError("Setup aborted (input closed).") from exc
    if reply.lower() in ("q", "quit", "exit"):
        raise RuntimeError("Setup cancelled by user.")
    return reply


def prompt_choice(
    header: str,
    options: Sequence[Tuple[str, str]],
    *,
    default_key: str = "",
    non_interactive_error: str = "Interactive choice required, but stdin is not a terminal.",
) -> str:
    """Present numbered/lettered options and return the chosen key."""
    if not sys.stdin.isatty():
        raise RuntimeError(non_interactive_error)
    valid = {k.lower(): k for k, _ in options}
    print(header)
    for key, desc in options:
        suffix = " (default)" if key == default_key else ""
        print(f"  [{key}] {desc}{suffix}")
    keys_hint = "/".join(k for k, _ in options)
    prompt = f"--> Select [{keys_hint}]" + (f" (Enter for {default_key}): " if default_key else ": ")
    while True:
        try:
            raw = input(prompt).strip()
        except EOFError as exc:
            raise RuntimeError("Setup aborted (input closed).") from exc
        if not raw and default_key:
            return default_key
        if raw.lower() in ("q", "quit", "exit") and "q" not in valid:
            raise RuntimeError("Setup cancelled by user.")
        if raw.lower() in valid:
            return valid[raw.lower()]
        print(f"Please choose one of: {keys_hint}", file=sys.stderr)


def prompt_existing_secret(prompt: str, preset: str, env_hint: str) -> str:
    if preset:
        return preset
    if not sys.stdin.isatty():
        raise RuntimeError(f"Non-interactive mode requires {env_hint} to be set.")
    try:
        val = getpass.getpass(prompt)
    except EOFError as exc:
        raise RuntimeError(f"Password input aborted (set {env_hint} for headless runs).") from exc
    if not val:
        raise RuntimeError("Password cannot be empty.")
    return val


def prompt_new_secret(
    label: str,
    *,
    preset: str = "",
    keep_value: str = "",
    allow_keep: bool = False,
    min_len: int = 8,
    max_len: int = 128,
    ascii_only: bool = True,
    allow_spaces: bool = True,
    env_hint: str = "PASSWORD",
) -> str:
    def _valid(candidate: str) -> bool:
        if not (min_len <= len(candidate) <= max_len):
            return False
        if ascii_only and not _is_printable_ascii(candidate, allow_spaces=allow_spaces):
            return False
        return True

    if preset and _valid(preset):
        return preset
    if not sys.stdin.isatty():
        if allow_keep and _valid(keep_value):
            return keep_value
        raise RuntimeError(
            f"Non-interactive mode requires {env_hint} ({min_len}-{max_len} chars)."
        )

    can_keep = allow_keep and _valid(keep_value)
    bound = f"{min_len}+" if max_len >= 128 else f"{min_len}-{max_len}"
    charset = " ASCII (no spaces)" if (ascii_only and not allow_spaces) else (" ASCII" if ascii_only else "")

    while True:
        prompt = (
            f"Choose {label} ({bound}{charset} chars, or Enter to keep current): "
            if can_keep
            else f"Choose {label} ({bound}{charset} characters): "
        )
        try:
            p1 = getpass.getpass(prompt)
        except EOFError as exc:
            raise RuntimeError(f"Password prompt aborted for {label}.") from exc
        if not p1 and can_keep:
            return keep_value
        if not (min_len <= len(p1) <= max_len):
            print(f"Password must be {bound} characters.", file=sys.stderr)
            continue
        if ascii_only and not _is_printable_ascii(p1, allow_spaces=allow_spaces):
            space_note = " (no spaces)" if not allow_spaces else ""
            print(f"Password must use printable ASCII characters{space_note} only.", file=sys.stderr)
            continue
        try:
            p2 = getpass.getpass(f"Confirm {label}: ")
        except EOFError as exc:
            raise RuntimeError(f"Password confirmation aborted for {label}.") from exc
        if p1 != p2:
            print("Passwords did not match; try again.", file=sys.stderr)
            continue
        return p1


class HardwareDriver(ABC):
    category: ClassVar[HardwareCategory]
    driver_id: ClassVar[str]
    driver_name: ClassVar[str]
    power_spec: ClassVar[str] = ""

    def __init__(self, registry: Optional["HardwareRegistry"] = None) -> None:
        self.registry = registry

    @property
    def driver_dir(self) -> Path:
        return Path(inspect.getfile(self.__class__)).resolve().parent

    def run_bash_helper(
        self,
        script_name: str,
        args: Sequence[str] = (),
        *,
        env: Optional[Mapping[str, str]] = None,
        check: bool = True,
        capture_output: bool = False,
        input_bytes: Optional[bytes] = None,
    ) -> subprocess.CompletedProcess[Any]:
        script_path = self.driver_dir / script_name
        if not script_path.is_file():
            raise FileNotFoundError(f"Driver helper script missing: {script_path}")
        merged_env = os.environ.copy()
        if env:
            merged_env.update(env)
        cmd = ["bash", str(script_path), *args]
        if input_bytes is not None:
            return subprocess.run(
                cmd,
                env=merged_env,
                input=input_bytes,
                capture_output=capture_output,
                check=check,
            )
        return subprocess.run(
            cmd,
            env=merged_env,
            text=True,
            capture_output=capture_output,
            check=check,
        )

    @abstractmethod
    def check(self) -> List[CheckItem]:
        """Run non-destructive live compliance checks for this device."""


class LaptopDriver(HardwareDriver):
    category: ClassVar[HardwareCategory] = "laptop"
    media_max_workers: ClassVar[int] = 1
    extra_packages: ClassVar[Tuple[str, ...]] = ()

    def install_hook(self, app_user: str, uid: int) -> None:
        return None

    def harden_hook(self, app_user: str, uid: int) -> None:
        return None

    @abstractmethod
    def collect_diagnostics(self) -> str:
        """Return model-specific hardware diagnostic text for crash reports."""


class RouterDriver(HardwareDriver):
    category: ClassVar[HardwareCategory] = "router"
    factory_ip: ClassVar[str]
    factory_setup_cidr: ClassVar[str]
    lan_port_label: ClassVar[str] = "LAN"

    @abstractmethod
    def configure(
        self,
        *,
        reset: bool = False,
        skip_update: bool = False,
        firmware_path: Optional[str] = None,
        target_ip: Optional[str] = None,
    ) -> None:
        """Initialize, optionally reset/update, configure, and verify the router."""


class WapDriver(HardwareDriver):
    category: ClassVar[HardwareCategory] = "wap"
    factory_ip: ClassVar[str]
    factory_setup_cidr: ClassVar[str]
    lan_port_label: ClassVar[str] = "LAN"

    @abstractmethod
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
        """Initialize, optionally reset/update, configure, and verify the WAP."""


class SwitchDriver(HardwareDriver):
    category: ClassVar[HardwareCategory] = "switch"
    ports: ClassVar[int] = 5
    managed: ClassVar[bool] = False

    @abstractmethod
    def configure(self, *, interactive: bool = False) -> None:
        """Configure a managed switch or confirm physical port/power labels."""
