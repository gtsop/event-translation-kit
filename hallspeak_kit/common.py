"""Shared host utilities, file state helpers, and /opt/hallspeak bundle syncing."""

from __future__ import annotations

import hashlib
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

DEFAULT_APP_DIR = Path("/opt/hallspeak")
DEFAULT_HALLSPEAK_IP = "10.10.10.10"
DEFAULT_ROUTER_IP = "10.10.10.1"
DEFAULT_WAP_IP = "10.10.10.2"
DEFAULT_RTC_PORT_START = "44400"
DEFAULT_RTC_PORT_END = "44401"
DEFAULT_HALLSPEAK_VERSION = "0.16.1"


@dataclass(frozen=True)
class DesktopUser:
    """Resolved non-root desktop operator account on the laptop."""

    name: str
    uid: int
    gid: int
    home: Path


def bundle_root() -> Path:
    """Return the repository root or ``/opt/hallspeak`` containing ``hallspeak_kit``."""
    return Path(__file__).resolve().parent.parent


def require_root(hint_cmd: str) -> None:
    """Exit with a clear message if the current process is not running as UID 0."""
    if os.geteuid() != 0:
        print(f"Run as root: sudo {hint_cmd}", file=sys.stderr)
        raise SystemExit(1)


def resolve_desktop_user() -> Optional[DesktopUser]:
    """Locate the primary non-root desktop user on the laptop."""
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
    """Read key=value entries from a dotenv file."""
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


def get_env_kv(path: Path, key: str, default: str = "") -> str:
    return read_env_file(path).get(key, default)


def set_env_kv(path: Path, key: str, value: str) -> bool:
    """Update or append ``key=value`` in ``path`` while preserving comments and inode."""
    lines: List[str] = []
    replaced = False
    if path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines():
            if raw.startswith(f"{key}="):
                lines.append(f"{key}={value}")
                replaced = True
            else:
                lines.append(raw)
    if not replaced:
        lines.append(f"{key}={value}")
    return write_if_changed(path, "\n".join(lines) + "\n", mode=0o644)


def write_if_changed(target: Path, content: str, mode: int = 0o644) -> bool:
    """Write ``content`` to ``target`` in-place (preserving inode for Docker bind mounts).

    Returns ``True`` if file content changed, or ``False`` if already identical.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        try:
            existing = target.read_text(encoding="utf-8")
            if existing == content:
                os.chmod(target, mode)
                return False
        except OSError:
            pass
        # Write in-place so existing inode stays valid for Docker single-file bind mounts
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


def dpkg_installed(pkg: str) -> bool:
    proc = subprocess.run(
        ["dpkg-query", "-W", "-f=${Status}", pkg],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "install ok installed"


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
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )


def sync_app_bundle(app_dir: Path, src_root: Optional[Path] = None) -> None:
    """Sync ``hallspeak_kit``, ``hardware``, ``scripts``, and ``desktop`` into ``/opt/hallspeak``."""
    root = (src_root or bundle_root()).resolve()
    app_resolved = app_dir.resolve() if app_dir.exists() else app_dir

    (app_dir / "data").mkdir(parents=True, exist_ok=True)
    (app_dir / "desktop").mkdir(parents=True, exist_ok=True)

    if root != app_resolved:
        _copy_tree_clean(root / "hallspeak_kit", app_dir / "hallspeak_kit")
        _copy_tree_clean(root / "hardware", app_dir / "hardware")
        _copy_tree_clean(root / "scripts", app_dir / "scripts")

    conf_dir = app_dir / "scripts" / "config"
    for desktop_file in conf_dir.glob("*.desktop"):
        shutil.copy2(desktop_file, app_dir / "desktop" / desktop_file.name)

    for py_script in (app_dir / "scripts").glob("*.py"):
        os.chmod(py_script, 0o755)
    for sh_helper in (app_dir / "hardware").rglob("*.sh"):
        os.chmod(sh_helper, 0o755)
    for py_helper in (app_dir / "hardware").rglob("*_api.py"):
        os.chmod(py_helper, 0o755)


def trust_desktop_file(desktop_path: Path, user: DesktopUser) -> None:
    """Mark an XFCE ``.desktop`` launcher executable and trusted via ``gio``."""
    if not desktop_path.is_file():
        return
    os.chmod(desktop_path, 0o755)
    if not shutil.which("gio"):
        return
    bus_sock = Path(f"/run/user/{user.uid}/bus")
    if not bus_sock.exists():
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
    """Install Hallspeak Admin, Guest QR Code, and autostart ``.desktop`` launchers."""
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
