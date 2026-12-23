"""Base classes and shared OS/network helpers for Hallspeak hardware drivers.

Each supported hardware model lives at ``hardware/<category>/<driver_id>/driver.py``
and subclasses ``LaptopDriver``, ``RouterDriver``, ``WapDriver``, or ``SwitchDriver``.
"""

from __future__ import annotations

import contextlib
import getpass
import http.client
import inspect
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass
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


def ping_host(eth_dev: str, host: str, *, count: int = 1, timeout: int = 1) -> bool:
    proc = subprocess.run(
        ["ping", "-I", eth_dev, "-c", str(count), "-W", str(timeout), host],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return proc.returncode == 0


def wait_for_ping(eth_dev: str, host: str, *, attempts: int, interval: float = 1.0) -> bool:
    import time

    for idx in range(attempts):
        if ping_host(eth_dev, host, count=1, timeout=1):
            return True
        if idx + 1 < attempts:
            time.sleep(interval)
    return False


@contextlib.contextmanager
def temporary_subnet(eth_dev: str, setup_cidr: str) -> Iterator[bool]:
    """Bind ``setup_cidr`` temporarily if its /24 is not already on ``eth_dev``."""
    install_signal_handlers()
    ip_only = setup_cidr.split("/", 1)[0]
    prefix_three = ".".join(ip_only.split(".")[:3]) + "."
    already_present = any(c.startswith(prefix_three) for c in list_ipv4_cidrs(eth_dev))
    added = False
    if not already_present and os.geteuid() == 0:
        subprocess.run(
            ["ip", "addr", "replace", setup_cidr, "dev", eth_dev],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        added = True
    try:
        yield added
    finally:
        if added:
            subprocess.run(
                ["ip", "addr", "del", setup_cidr, "dev", eth_dev],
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


def _is_printable_ascii(text: str) -> bool:
    return all(32 <= ord(ch) <= 126 for ch in text)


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
    env_hint: str = "PASSWORD",
) -> str:
    def _valid(candidate: str) -> bool:
        if not (min_len <= len(candidate) <= max_len):
            return False
        if ascii_only and not _is_printable_ascii(candidate):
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
    charset = " ASCII" if ascii_only else ""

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
        if ascii_only and not _is_printable_ascii(p1):
            print("Password must use printable ASCII characters only.", file=sys.stderr)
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
