"""Abstract base classes and shared utilities for Hallspeak hardware drivers.

Adding support for a new piece of kit hardware requires creating a single
driver module at ``hardware/<category>/<driver_id>/driver.py`` that subclasses
one of the four role interfaces:

- :class:`LaptopDriver` (``hardware/laptop/<id>/driver.py``)
- :class:`RouterDriver` (``hardware/router/<id>/driver.py``)
- :class:`WapDriver`    (``hardware/wap/<id>/driver.py``)
- :class:`SwitchDriver` (``hardware/switch/<id>/driver.py``)

Driver methods may execute pure Python or delegate low-level OS/SSH work to a
co-located shell script via :meth:`HardwareDriver.run_bash_helper`.
"""

from __future__ import annotations

import contextlib
import inspect
import os
import re
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Dict, Iterator, List, Literal, Mapping, Optional, Sequence, Tuple

if TYPE_CHECKING:
    from .registry import HardwareRegistry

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


@dataclass(frozen=True)
class CheckItem:
    """Single compliance or health check result emitted by a driver or host check."""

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


def detect_ethernet_device() -> Optional[str]:
    """Return the primary wired Ethernet interface name on the host (e.g. ``enp0s25``)."""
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
    """Read ``/sys/class/net/<eth_dev>/<attr>`` safely."""
    path = Path("/sys/class/net") / eth_dev / attr
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return default


def has_carrier(eth_dev: str) -> bool:
    """Return True if physical Ethernet link carrier is detected on ``eth_dev``."""
    return read_sysfs_net(eth_dev, "carrier", "0") == "1"


def list_ipv4_cidrs(eth_dev: str) -> List[str]:
    """Return IPv4 ``addr/prefix`` strings currently assigned to ``eth_dev``."""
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
    """Send ICMP echo request(s) bound to ``eth_dev``."""
    proc = subprocess.run(
        ["ping", "-I", eth_dev, "-c", str(count), "-W", str(timeout), host],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return proc.returncode == 0


@contextlib.contextmanager
def temporary_subnet(eth_dev: str, setup_cidr: str) -> Iterator[bool]:
    """Ensure ``setup_cidr``'s /24 subnet is reachable on ``eth_dev``, cleaning up on exit.

    Yields ``True`` if a temporary address was added by this context manager (and will be
    removed on exit), or ``False`` if an address in the same /24 was already present.
    """
    ip_only = setup_cidr.split("/", 1)[0]
    prefix_three = ".".join(ip_only.split(".")[:3]) + "."
    existing = list_ipv4_cidrs(eth_dev)
    already_present = any(c.startswith(prefix_three) for c in existing)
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
    """Remove all IPv4 addresses starting with ``prefix`` (e.g. ``192.168.8.``) from ``eth_dev``."""
    for cidr in list_ipv4_cidrs(eth_dev):
        if cidr.startswith(prefix):
            subprocess.run(
                ["ip", "addr", "del", cidr, "dev", eth_dev],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )


def strip_non_kit_ips(eth_dev: str, hallspeak_ip: str = "10.10.10.10") -> None:
    """Remove all IPv4 addresses from ``eth_dev`` except ``<hallspeak_ip>/24``."""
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
    """Ensure ``<hallspeak_ip>/24`` is bound to ``eth_dev``."""
    keep_cidr = f"{hallspeak_ip}/24"
    if keep_cidr not in list_ipv4_cidrs(eth_dev):
        subprocess.run(
            ["ip", "addr", "replace", keep_cidr, "dev", eth_dev],
            check=False,
        )


class HardwareDriver(ABC):
    """Abstract base class for every hardware driver in the kit."""

    category: ClassVar[HardwareCategory]
    driver_id: ClassVar[str]
    driver_name: ClassVar[str]
    power_spec: ClassVar[str] = ""

    def __init__(self, registry: Optional["HardwareRegistry"] = None) -> None:
        self.registry = registry

    @property
    def driver_dir(self) -> Path:
        """Directory containing this concrete driver module and any helper scripts."""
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
        """Execute a co-located bash helper script inside ``self.driver_dir``."""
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
    """Interface for kit server laptop hardware drivers."""

    category: ClassVar[HardwareCategory] = "laptop"
    media_max_workers: ClassVar[int] = 1
    extra_packages: ClassVar[Tuple[str, ...]] = ()

    @abstractmethod
    def install_hook(self, app_user: str, uid: int) -> None:
        """Run model-specific setup steps during ``install.py``."""

    @abstractmethod
    def harden_hook(self, app_user: str, uid: int) -> None:
        """Run model-specific power/desktop hardening steps during ``harden.py``."""

    @abstractmethod
    def collect_diagnostics(self) -> str:
        """Return model-specific hardware diagnostic text for crash reports."""


class RouterDriver(HardwareDriver):
    """Interface for offline DHCP/DNS router hardware drivers."""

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
        """Initialize, optionally factory-reset/update, configure, and verify the router."""


class WapDriver(HardwareDriver):
    """Interface for 5 GHz Wireless Access Point hardware drivers."""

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
        """Initialize, optionally factory-reset/update, configure, and verify the WAP."""


class SwitchDriver(HardwareDriver):
    """Interface for Ethernet backplane switch hardware drivers."""

    category: ClassVar[HardwareCategory] = "switch"
    ports: ClassVar[int] = 5
    managed: ClassVar[bool] = False

    @abstractmethod
    def configure(self, *, interactive: bool = False) -> None:
        """Configure a managed switch or display/confirm physical port & power labels."""
