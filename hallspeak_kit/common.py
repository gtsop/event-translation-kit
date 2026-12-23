"""Shared host utilities, file state helpers, local probes, and bundle syncing."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import ipaddress
import os
import pwd
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

from hardware.base import (
    dpkg_installed,
    install_signal_handlers,
    read_kv_file,
    update_kv_file,
    write_text_if_changed,
)

DEFAULT_APP_DIR = Path("/opt/hallspeak")
DEFAULT_HALLSPEAK_IP = "10.10.10.10"
DEFAULT_ROUTER_IP = "10.10.10.1"
DEFAULT_WAP_IP = "10.10.10.2"
DEFAULT_RTC_PORT_START = "44400"
DEFAULT_RTC_PORT_END = "44401"
DEFAULT_HALLSPEAK_VERSION = "0.16.1"


@dataclass(frozen=True)
class DesktopUser:
    name: str
    uid: int
    gid: int
    home: Path


def bundle_root() -> Path:
    return Path(__file__).resolve().parent.parent


def require_root(hint_cmd: str) -> None:
    install_signal_handlers()
    if os.geteuid() != 0:
        print(f"Run as root: sudo {hint_cmd}", file=sys.stderr)
        raise SystemExit(1)


def add_hardware_override_args(parser: argparse.ArgumentParser, *, include_reselect: bool = True) -> None:
    if include_reselect:
        parser.add_argument("--reselect", action="store_true", help="Re-prompt for supported hardware models")
    parser.add_argument(
        "-y",
        "--yes",
        "--non-interactive",
        dest="auto_yes",
        action="store_true",
        help="Accept defaults non-interactively",
    )
    parser.add_argument("--laptop", help="Laptop driver ID")
    parser.add_argument("--router", help="Router driver ID")
    parser.add_argument("--wap", help="WAP driver ID")
    parser.add_argument("--switch", help="Switch driver ID")


def resolve_desktop_user() -> Optional[DesktopUser]:
    candidates: List[str] = []
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user:
        candidates.append(sudo_user)

    try:
        proc = subprocess.run(["logname"], capture_output=True, text=True, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            candidates.append(proc.stdout.strip())
    except FileNotFoundError:
        pass

    autologin_conf = Path("/etc/lightdm/lightdm.conf.d/50-hallspeak-autologin.conf")
    if autologin_conf.is_file():
        try:
            for line in autologin_conf.read_text(encoding="utf-8").splitlines():
                if line.startswith("autologin-user="):
                    candidates.append(line.split("=", 1)[1].strip())
                    break
        except OSError:
            pass

    for entry in pwd.getpwall():
        if 1000 <= entry.pw_uid < 60000 and entry.pw_name != "nobody":
            candidates.append(entry.pw_name)

    for name in candidates:
        if not name or name == "root":
            continue
        try:
            pw = pwd.getpwnam(name)
            return DesktopUser(name=pw.pw_name, uid=pw.pw_uid, gid=pw.pw_gid, home=Path(pw.pw_dir))
        except KeyError:
            continue
    return None


def read_env_file(path: Path) -> Dict[str, str]:
    return read_kv_file(path)


def get_env_kv(path: Path, key: str, default: str = "") -> str:
    return read_kv_file(path).get(key, default)


def set_env_kv(path: Path, key: str, value: str) -> bool:
    return update_kv_file(path, {key: value}, mode=0o644, preserve_inode=True)


def update_env_file(path: Path, updates: Mapping[str, str]) -> bool:
    return update_kv_file(path, updates, mode=0o644, preserve_inode=True)


def write_if_changed(target: Path, content: str, mode: int = 0o644) -> bool:
    return write_text_if_changed(target, content, mode=mode, preserve_inode=True)


class _BrowserHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection omitting TLS SNI on literal IP addresses (RFC 6066)."""

    def connect(self) -> None:
        sock = socket.create_connection((self.host, self.port), self.timeout, self.source_address)
        try:
            ipaddress.ip_address(self.host)
            server_hostname: Optional[str] = None
        except ValueError:
            server_hostname = self.host
        self.sock = self._context.wrap_socket(sock, server_hostname=server_hostname)


def probe_local_http(
    path: str = "/api/version",
    *,
    https: bool = True,
    timeout: float = 2.0,
    host: str = "127.0.0.1",
) -> Tuple[int, Dict[str, str]]:
    try:
        if https:
            ctx = ssl._create_unverified_context()
            conn: http.client.HTTPConnection = _BrowserHTTPSConnection(
                host, 443, timeout=timeout, context=ctx
            )
        else:
            conn = http.client.HTTPConnection(host, 80, timeout=timeout)
        try:
            conn.request("GET" if path == "/api/version" else "HEAD", path)
            resp = conn.getresponse()
            resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}
        finally:
            conn.close()
    except Exception:
        return 0, {}


def wait_local_https(seconds: int = 15, *, host: str = "127.0.0.1") -> bool:
    for idx in range(seconds):
        status, _ = probe_local_http("/api/version", https=True, timeout=2.0, host=host)
        if 200 <= status < 400:
            return True
        if idx + 1 < seconds:
            time.sleep(1)
    return False


def ufw_rules_match_spec(
    ufw_out: str,
    rtc_start: str,
    rtc_end: str,
    *,
    allow_ssh: Optional[bool] = None,
) -> bool:
    """Verify ``ufw status verbose`` matches the exact Hallspeak firewall spec."""
    if "Status: active" not in ufw_out or "Default: deny (incoming), allow (outgoing)" not in ufw_out:
        return False

    lines = ufw_out.splitlines()
    divider_idx = next((i for i, ln in enumerate(lines) if re.match(r"^--+\s+--+", ln)), -1)
    if divider_idx < 0:
        return False

    v4_rule_lines = [
        ln.strip()
        for ln in lines[divider_idx + 1 :]
        if ln.strip() and "(v6)" not in ln
    ]

    has_ssh = any(re.match(r"^22/tcp\s+ALLOW IN", ln) for ln in v4_rule_lines)
    if allow_ssh is True and not has_ssh:
        return False
    if allow_ssh is False and has_ssh:
        return False

    expected_count = 5 if (allow_ssh is True or (allow_ssh is None and has_ssh)) else 4
    if len(v4_rule_lines) != expected_count:
        return False

    required_patterns = (
        r"^80/tcp\s+ALLOW IN",
        r"^443/tcp\s+ALLOW IN",
        rf"^{re.escape(rtc_start)}:{re.escape(rtc_end)}/tcp\s+ALLOW IN",
        rf"^{re.escape(rtc_start)}:{re.escape(rtc_end)}/udp\s+ALLOW IN",
    )
    return all(any(re.match(pat, ln) for ln in v4_rule_lines) for pat in required_patterns)


def ensure_persistent_journal() -> str:
    Path("/var/log/journal").mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["systemd-tmpfiles", "--create", "--prefix", "/var/log/journal"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    changed = write_if_changed(
        Path("/etc/systemd/journald.conf.d/99-hallspeak-persist.conf"),
        "[Journal]\nStorage=persistent\nSystemMaxUse=200M\n",
    )
    if changed:
        subprocess.run(["systemctl", "restart", "systemd-journald"], check=True)
        return "Configured persistent journal (/var/log/journal, max 200M)."
    return "Persistent journal already configured (/var/log/journal, max 200M)."


def ensure_apt_packages(packages: Iterable[str]) -> None:
    missing: List[str] = []
    for pkg in packages:
        if not pkg:
            continue
        if pkg == "firefox" and shutil.which("firefox"):
            continue
        if not dpkg_installed(pkg):
            missing.append(pkg)
    if not missing:
        return
    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    subprocess.run(["apt-get", "update"], env=env, check=True)
    subprocess.run(["apt-get", "install", "-y", *missing], env=env, check=True)


def _copy_tree_clean(src: Path, dst: Path) -> None:
    if src.resolve() == dst.resolve():
        return
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))


def _tree_digests(base: Path) -> Dict[str, bytes]:
    digests: Dict[str, bytes] = {}
    if not base.is_dir():
        return digests
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        root_p = Path(root)
        for fname in files:
            if fname.endswith((".pyc", ".pyo")):
                continue
            fpath = root_p / fname
            rel = str(fpath.relative_to(base))
            digests[rel] = hashlib.sha256(fpath.read_bytes()).digest()
    return digests


def bundle_is_synced(app_dir: Path, src_root: Optional[Path] = None) -> bool:
    root = (src_root or bundle_root()).resolve()
    if not app_dir.is_dir():
        return False
    if app_dir.resolve() == root:
        return True
    for subdir in ("hallspeak_kit", "hardware", "scripts"):
        if _tree_digests(root / subdir) != _tree_digests(app_dir / subdir):
            return False
    return True


def sync_app_bundle(app_dir: Path, src_root: Optional[Path] = None) -> None:
    root = (src_root or bundle_root()).resolve()
    app_resolved = app_dir.resolve() if app_dir.exists() else app_dir

    (app_dir / "data").mkdir(parents=True, exist_ok=True)
    if root != app_resolved:
        _copy_tree_clean(root / "hallspeak_kit", app_dir / "hallspeak_kit")
        _copy_tree_clean(root / "hardware", app_dir / "hardware")
        _copy_tree_clean(root / "scripts", app_dir / "scripts")

    desktop_staging = app_dir / "desktop"
    if desktop_staging.exists():
        shutil.rmtree(desktop_staging)
    desktop_staging.mkdir(parents=True, exist_ok=True)
    for desktop_file in (app_dir / "scripts" / "config").glob("*.desktop"):
        shutil.copy2(desktop_file, desktop_staging / desktop_file.name)

    for py_script in (app_dir / "scripts").glob("*.py"):
        os.chmod(py_script, 0o755)
    for sh_helper in (app_dir / "hardware").rglob("*.sh"):
        os.chmod(sh_helper, 0o755)


def trust_desktop_file(desktop_path: Path, user: DesktopUser) -> None:
    if not desktop_path.is_file():
        return
    os.chmod(desktop_path, 0o755)
    bus_sock = Path(f"/run/user/{user.uid}/bus")
    if not shutil.which("gio") or not bus_sock.is_socket():
        return
    checksum = hashlib.sha256(desktop_path.read_bytes()).hexdigest()
    dbus_addr = f"unix:path={bus_sock}"
    for args in (
        ["-t", "string", str(desktop_path), "metadata::xfce-exe-checksum", checksum],
        [str(desktop_path), "metadata::trusted", "true"],
    ):
        subprocess.run(
            ["sudo", "-u", user.name, "env", f"DBUS_SESSION_BUS_ADDRESS={dbus_addr}", "gio", "set", *args],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )


def install_desktop_launchers(app_dir: Path, user: DesktopUser) -> None:
    desktop_dir = user.home / "Desktop"
    autostart_dir = user.home / ".config" / "autostart"
    apps_dir = user.home / ".local" / "share" / "applications"

    for d in (desktop_dir, autostart_dir, apps_dir):
        d.mkdir(parents=True, exist_ok=True)
        os.chown(d, user.uid, user.gid)

    pairs = [
        (app_dir / "desktop" / "hallspeak-admin.desktop", desktop_dir / "hallspeak-admin.desktop", 0o755),
        (app_dir / "desktop" / "hallspeak-guest-qr.desktop", desktop_dir / "hallspeak-guest-qr.desktop", 0o755),
        (app_dir / "desktop" / "hallspeak-admin.desktop", apps_dir / "hallspeak-admin.desktop", 0o644),
        (app_dir / "desktop" / "hallspeak-guest-qr.desktop", apps_dir / "hallspeak-guest-qr.desktop", 0o644),
        (app_dir / "desktop" / "hallspeak-autostart.desktop", autostart_dir / "hallspeak-autostart.desktop", 0o644),
    ]
    for src, dst, mode in pairs:
        shutil.copy2(src, dst)
        os.chmod(dst, mode)
        os.chown(dst, user.uid, user.gid)

    trust_desktop_file(desktop_dir / "hallspeak-admin.desktop", user)
    trust_desktop_file(desktop_dir / "hallspeak-guest-qr.desktop", user)


def chown_recursive(path: Path, uid: int, gid: int) -> None:
    if not path.exists():
        return
    os.chown(path, uid, gid)
    if path.is_dir():
        for root, dirs, files in os.walk(path):
            root_p = Path(root)
            for d in dirs:
                os.chown(root_p / d, uid, gid)
            for f in files:
                os.chown(root_p / f, uid, gid)


__all__ = [
    "DEFAULT_APP_DIR",
    "DEFAULT_HALLSPEAK_IP",
    "DEFAULT_HALLSPEAK_VERSION",
    "DEFAULT_ROUTER_IP",
    "DEFAULT_RTC_PORT_END",
    "DEFAULT_RTC_PORT_START",
    "DEFAULT_WAP_IP",
    "DesktopUser",
    "add_hardware_override_args",
    "bundle_is_synced",
    "bundle_root",
    "chown_recursive",
    "dpkg_installed",
    "ensure_apt_packages",
    "ensure_persistent_journal",
    "get_env_kv",
    "install_desktop_launchers",
    "probe_local_http",
    "read_env_file",
    "require_root",
    "resolve_desktop_user",
    "set_env_kv",
    "sync_app_bundle",
    "trust_desktop_file",
    "ufw_rules_match_spec",
    "update_env_file",
    "wait_local_https",
    "write_if_changed",
]
