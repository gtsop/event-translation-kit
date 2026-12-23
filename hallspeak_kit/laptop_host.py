"""Laptop installation and field hardening orchestration."""

from __future__ import annotations

import http.client
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Dict, Mapping, Optional

from hardware.base import detect_ethernet_device, strip_non_kit_ips
from hardware.registry import HardwareRegistry

from .common import (
    DEFAULT_APP_DIR,
    DEFAULT_HALLSPEAK_IP,
    DEFAULT_HALLSPEAK_VERSION,
    DEFAULT_RTC_PORT_END,
    DEFAULT_RTC_PORT_START,
    DesktopUser,
    bundle_root,
    chown_recursive,
    dpkg_installed,
    ensure_apt_packages,
    get_env_kv,
    install_desktop_launchers,
    read_env_file,
    resolve_desktop_user,
    set_env_kv,
    sync_app_bundle,
    write_if_changed,
)


def _read_os_release() -> Dict[str, str]:
    path = Path("/etc/os-release")
    if not path.is_file():
        return {}
    return read_env_file(path)


def _install_docker_engine() -> None:
    has_docker = bool(shutil.which("docker"))
    has_compose = (
        has_docker
        and subprocess.run(
            ["docker", "compose", "version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        == 0
    )
    if has_docker and has_compose:
        return

    print("==> Installing Docker Engine + Compose plugin")
    keyrings = Path("/etc/apt/keyrings")
    keyrings.mkdir(parents=True, exist_ok=True, mode=0o755)
    os_rel = _read_os_release()
    distro_id = os_rel.get("ID", "ubuntu")
    id_like = os_rel.get("ID_LIKE", "")
    docker_os = "ubuntu" if (distro_id == "linuxmint" or "ubuntu" in id_like) else distro_id
    codename = os_rel.get("UBUNTU_CODENAME") or os_rel.get("VERSION_CODENAME", "noble")

    gpg_file = keyrings / "docker.asc"
    if not gpg_file.is_file():
        for url in (
            f"https://download.docker.com/linux/{distro_id}/gpg",
            "https://download.docker.com/linux/ubuntu/gpg",
        ):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Hallspeak-Kit/0.2"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    gpg_file.write_bytes(resp.read())
                os.chmod(gpg_file, 0o644)
                break
            except Exception:
                continue

    arch = subprocess.run(
        ["dpkg", "--print-architecture"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    repo_line = (
        f"deb [arch={arch} signed-by=/etc/apt/keyrings/docker.asc] "
        f"https://download.docker.com/linux/{docker_os} {codename} stable\n"
    )
    write_if_changed(Path("/etc/apt/sources.list.d/docker.list"), repo_line, mode=0o644)

    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    subprocess.run(["apt-get", "update"], env=env, check=True)
    subprocess.run(
        ["apt-get", "install", "-y", "docker-ce", "docker-ce-cli", "containerd.io", "docker-compose-plugin"],
        env=env,
        check=True,
    )


def _ensure_hostname_hallspeak() -> None:
    subprocess.run(["hostnamectl", "set-hostname", "hallspeak"], check=True)
    hosts_path = Path("/etc/hosts")
    lines = hosts_path.read_text(encoding="utf-8").splitlines() if hosts_path.is_file() else []
    updated = False
    out_lines = []
    for line in lines:
        if re.match(r"^127\.0\.1\.1\s+", line):
            out_lines.append("127.0.1.1\thallspeak")
            updated = True
        else:
            out_lines.append(line)
    if not updated:
        out_lines.append("127.0.1.1\thallspeak")
    write_if_changed(hosts_path, "\n".join(out_lines) + "\n", mode=0o644)


def _strip_legacy_hallspeak_lan_host() -> None:
    hosts_path = Path("/etc/hosts")
    if not hosts_path.is_file():
        return
    lines = hosts_path.read_text(encoding="utf-8").splitlines()
    filtered = [ln for ln in lines if not re.search(r"\s+hallspeak\.lan(\s|$)", ln)]
    if filtered != lines:
        write_if_changed(hosts_path, "\n".join(filtered) + "\n", mode=0o644)


def _have_cached_images(ver: str) -> bool:
    for img in (f"ghcr.io/simon-vajda/hallspeak:{ver}", "caddy:2"):
        res = subprocess.run(
            ["docker", "image", "inspect", img],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if res.returncode != 0:
            return False
    return True


def _wait_for_local_https_ready(seconds: int = 15) -> bool:
    ctx = ssl._create_unverified_context()
    for _ in range(seconds):
        try:
            conn = http.client.HTTPSConnection("127.0.0.1", 443, timeout=2.0, context=ctx)
            conn.request("GET", "/api/version")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            if 200 <= resp.status < 400:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def run_install(
    *,
    reselect: bool = False,
    auto_yes: bool = False,
    overrides: Optional[Mapping[str, Optional[str]]] = None,
    app_dir: Path = DEFAULT_APP_DIR,
) -> None:
    """Install or repair the base Hallspeak + Caddy + XFCE desktop setup on the kit laptop."""
    registry = HardwareRegistry()
    selection = registry.ensure_selection(
        force_prompt=reselect,
        auto_yes=auto_yes,
        overrides=overrides,
    )
    laptop_driver = registry.get_laptop_driver(selection.laptop)

    user = resolve_desktop_user()
    if user is None:
        print(
            "Could not detect a non-root desktop user. Create or log in as a normal user and run: sudo ./install.py",
            file=sys.stderr,
        )
        raise SystemExit(1)

    print("==> Ensuring base packages")
    ensure_apt_packages(
        [
            "ca-certificates",
            "curl",
            "gnupg",
            "python3",
            "apt-transport-https",
            "software-properties-common",
            "firefox",
            "network-manager",
            "network-manager-gnome",
            "qrencode",
            "zenity",
            *laptop_driver.extra_packages,
        ]
    )

    print("==> Ensuring lightweight desktop (XFCE)")
    if not dpkg_installed("lightdm") and not dpkg_installed("gdm3"):
        ensure_apt_packages(["xfce4", "xfce4-goodies", "xfce4-terminal", "lightdm", "lightdm-gtk-greeter"])
        subprocess.run(["systemctl", "enable", "lightdm"], check=True)
        subprocess.run(["systemctl", "set-default", "graphical.target"], check=True)
    elif not any(dpkg_installed(p) for p in ("xfce4", "ubuntu-desktop", "xubuntu-desktop")):
        ensure_apt_packages(["xfce4", "xfce4-goodies", "xfce4-terminal"])

    if dpkg_installed("lightdm"):
        write_if_changed(
            Path("/etc/lightdm/lightdm.conf.d/50-hallspeak-autologin.conf"),
            f"[Seat:*]\nautologin-user={user.name}\nautologin-user-timeout=0\nuser-session=xfce\n",
            mode=0o644,
        )

    _install_docker_engine()

    static_config = get_env_kv(app_dir / ".env", "HALLSPEAK_STATIC_CONFIG")

    subprocess.run(
        ["systemctl", "unmask", "docker.service", "docker.socket"],
        stderr=subprocess.DEVNULL,
        check=False,
    )
    subprocess.run(["systemctl", "enable", "--now", "docker"], check=True)
    subprocess.run(["systemctl", "enable", "--now", "NetworkManager"], check=False)

    print("==> Hostname hallspeak")
    _ensure_hostname_hallspeak()

    print("==> Syncing /opt/hallspeak")
    root = bundle_root()
    conf_dir = root / "scripts" / "config"
    sync_app_bundle(app_dir, root)

    write_if_changed(app_dir / "compose.yaml", (conf_dir / "compose.yaml").read_text(encoding="utf-8"))
    if static_config != "1" or not (app_dir / "Caddyfile").is_file():
        write_if_changed(app_dir / "Caddyfile", (conf_dir / "Caddyfile.base").read_text(encoding="utf-8"))

    env_file = app_dir / ".env"
    if not env_file.is_file():
        shutil.copy2(conf_dir / "env.template", env_file)

    set_env_kv(env_file, "PUID", str(user.uid))
    set_env_kv(env_file, "PGID", str(user.gid))
    set_env_kv(env_file, "MEDIA_MAX_WORKERS", str(laptop_driver.media_max_workers))
    if not get_env_kv(env_file, "PUBLIC_ADDRESS"):
        set_env_kv(env_file, "PUBLIC_ADDRESS", "127.0.0.1")

    laptop_driver.install_hook(user.name, user.uid)

    subprocess.run(["usermod", "-aG", "docker", user.name], check=False)
    for top_item in (app_dir, app_dir / "compose.yaml", app_dir / "Caddyfile", env_file):
        if top_item.exists():
            os.chown(top_item, user.uid, user.gid)
    for subdir in ("hallspeak_kit", "hardware", "scripts", "desktop", "data"):
        chown_recursive(app_dir / subdir, user.uid, user.gid)

    print("==> Desktop shortcuts + login autostart")
    install_desktop_launchers(app_dir, user)

    print("==> Ensuring Docker images")
    ver = get_env_kv(env_file, "HALLSPEAK_VERSION") or DEFAULT_HALLSPEAK_VERSION
    have_images = _have_cached_images(ver)
    pull_env = os.environ.copy()
    pull_env["COMPOSE_PROJECT_NAME"] = "hallspeak"
    pull_res = subprocess.run(
        ["docker", "compose", "--env-file", ".env", "pull"],
        cwd=str(app_dir),
        env=pull_env,
        check=False,
    )
    if pull_res.returncode != 0:
        if have_images:
            print("Warning: image pull failed (offline?), continuing with cached local images.", file=sys.stderr)
        else:
            print(
                "Error: required Docker images are missing and pull failed. Connect to the internet and re-run.",
                file=sys.stderr,
            )
            raise SystemExit(1)

    print("==> Installing systemd units")
    for unit_name in (
        "hallspeak.service",
        "hallspeak-address-refresh.service",
        "hallspeak-address-refresh.path",
    ):
        write_if_changed(
            Path("/etc/systemd/system") / unit_name,
            (conf_dir / unit_name).read_text(encoding="utf-8"),
        )

    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "unmask", "hallspeak.service"], stderr=subprocess.DEVNULL, check=False)
    subprocess.run(["systemctl", "enable", "hallspeak.service"], check=True)

    if static_config == "1":
        subprocess.run(
            ["systemctl", "disable", "--now", "hallspeak-address-refresh.path"],
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        subprocess.run(["systemctl", "enable", "--now", "hallspeak-address-refresh.path"], check=True)

    print("==> Starting Hallspeak")
    subprocess.run(["systemctl", "restart", "hallspeak.service"], check=True)

    pub_ip = get_env_kv(env_file, "PUBLIC_ADDRESS") or "127.0.0.1"
    print(
        f"\nInstalled / verified Hallspeak server on laptop ({laptop_driver.driver_name}).\n\n"
        f"  Desktop: XFCE (auto-login as {user.name})\n"
        '  Shortcuts on the Desktop: "Hallspeak Admin" and "Guest QR Code"\n'
        f"  Admin URL: https://{pub_ip}/admin (or https://127.0.0.1/admin)\n\n"
        "  Next step for field kit: sudo ./harden.py"
    )


def _converge_ufw(rtc_start: str, rtc_end: str, allow_ssh: bool) -> None:
    ufw_out = subprocess.run(["ufw", "status", "verbose"], capture_output=True, text=True, check=False).stdout
    expected_v4_rules = 5 if allow_ssh else 4
    actual_v4_rules = len(re.findall(r"^\d+(?::\d+)?/(?:tcp|udp)\s+ALLOW IN", ufw_out, re.MULTILINE))

    needs_apply = not (
        "Status: active" in ufw_out
        and "Default: deny (incoming), allow (outgoing)" in ufw_out
        and actual_v4_rules == expected_v4_rules
        and bool(re.search(r"^80/tcp\s+ALLOW IN.*# hallspeak-http", ufw_out, re.MULTILINE))
        and bool(re.search(r"^443/tcp\s+ALLOW IN.*# hallspeak-https", ufw_out, re.MULTILINE))
        and bool(re.search(rf"^{re.escape(rtc_start)}:{re.escape(rtc_end)}/tcp\s+ALLOW IN", ufw_out, re.MULTILINE))
        and bool(re.search(rf"^{re.escape(rtc_start)}:{re.escape(rtc_end)}/udp\s+ALLOW IN", ufw_out, re.MULTILINE))
        and (not allow_ssh or bool(re.search(r"^22/tcp\s+ALLOW IN.*# ssh-admin", ufw_out, re.MULTILINE)))
    )

    if needs_apply:
        subprocess.run(["ufw", "--force", "reset"], stdout=subprocess.DEVNULL, check=True)
        for bak in Path("/etc/ufw").glob("*.rules.[0-9]*"):
            bak.unlink(missing_ok=True)
        subprocess.run(["ufw", "default", "deny", "incoming"], stdout=subprocess.DEVNULL, check=True)
        subprocess.run(["ufw", "default", "allow", "outgoing"], stdout=subprocess.DEVNULL, check=True)
        subprocess.run(
            ["ufw", "allow", "80/tcp", "comment", "hallspeak-http"],
            stdout=subprocess.DEVNULL,
            check=True,
        )
        subprocess.run(
            ["ufw", "allow", "443/tcp", "comment", "hallspeak-https"],
            stdout=subprocess.DEVNULL,
            check=True,
        )
        subprocess.run(
            ["ufw", "allow", f"{rtc_start}:{rtc_end}/tcp", "comment", "hallspeak-rtc-tcp"],
            stdout=subprocess.DEVNULL,
            check=True,
        )
        subprocess.run(
            ["ufw", "allow", f"{rtc_start}:{rtc_end}/udp", "comment", "hallspeak-rtc-udp"],
            stdout=subprocess.DEVNULL,
            check=True,
        )
        if allow_ssh:
            subprocess.run(
                ["ufw", "allow", "22/tcp", "comment", "ssh-admin"],
                stdout=subprocess.DEVNULL,
                check=True,
            )
        subprocess.run(["ufw", "--force", "enable"], stdout=subprocess.DEVNULL, check=True)

    subprocess.run(["ufw", "status", "verbose"], check=False)


def _converge_wired_ethernet(hallspeak_ip: str) -> None:
    carrier_conf = "[device-hallspeak-ethernet]\nmatch-device=type:ethernet\nignore-carrier=1\n"
    if write_if_changed(Path("/etc/NetworkManager/conf.d/99-hallspeak-carrier.conf"), carrier_conf):
        subprocess.run(["systemctl", "restart", "NetworkManager"], check=True)
    else:
        subprocess.run(["nmcli", "general", "reload", "conf"], stderr=subprocess.DEVNULL, check=False)

    eth_dev = detect_ethernet_device()
    if not eth_dev:
        print(
            f"Note: no wired Ethernet interface found via nmcli; configure {hallspeak_ip}/24 manually.",
            file=sys.stderr,
        )
        return

    subprocess.run(["nmcli", "device", "set", eth_dev, "managed", "yes"], stderr=subprocess.DEVNULL, check=False)
    con_name = "hallspeak-lan"
    keep_uuid = ""
    cons = subprocess.run(
        ["nmcli", "-t", "-f", "UUID,TYPE,NAME", "connection", "show"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.splitlines()

    for line in cons:
        parts = line.split(":", 2)
        if len(parts) != 3 or parts[1] != "802-3-ethernet":
            continue
        cuuid, _, cname = parts
        if cname == con_name:
            if not keep_uuid:
                keep_uuid = cuuid
            else:
                subprocess.run(
                    ["nmcli", "connection", "delete", "uuid", cuuid],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
        else:
            subprocess.run(
                ["nmcli", "connection", "modify", "uuid", cuuid, "connection.autoconnect", "no"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

    nm_settings = [
        "ipv4.method",
        "manual",
        "ipv4.addresses",
        f"{hallspeak_ip}/24",
        "ipv4.gateway",
        "",
        "ipv4.dns",
        "",
        "ipv4.never-default",
        "yes",
        "ipv6.method",
        "disabled",
        "connection.autoconnect",
        "yes",
        "connection.autoconnect-priority",
        "100",
    ]
    if not keep_uuid:
        subprocess.run(
            ["nmcli", "connection", "add", "type", "ethernet", "ifname", eth_dev, "con-name", con_name, *nm_settings],
            stdout=subprocess.DEVNULL,
            check=True,
        )
    else:
        subprocess.run(
            ["nmcli", "connection", "modify", "uuid", keep_uuid, "connection.interface-name", eth_dev, *nm_settings],
            check=True,
        )

    subprocess.run(["nmcli", "connection", "up", con_name], stdout=subprocess.DEVNULL, check=False)
    strip_non_kit_ips(eth_dev, hallspeak_ip)


def run_harden(
    *,
    reselect: bool = False,
    auto_yes: bool = False,
    overrides: Optional[Mapping[str, Optional[str]]] = None,
    app_dir: Path = DEFAULT_APP_DIR,
) -> None:
    """Configure or repair the kit laptop for field operation."""
    if not shutil.which("docker") or (
        subprocess.run(
            ["docker", "compose", "version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        != 0
    ):
        print(
            "Error: Docker Engine / Compose plugin is not installed yet. Run 'sudo ./install.py' first.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    registry = HardwareRegistry()
    selection = registry.ensure_selection(
        force_prompt=reselect,
        auto_yes=auto_yes,
        overrides=overrides,
    )
    laptop_driver = registry.get_laptop_driver(selection.laptop)
    max_workers = os.environ.get("MEDIA_MAX_WORKERS") or str(laptop_driver.media_max_workers)
    hallspeak_ip = os.environ.get("HALLSPEAK_IP", DEFAULT_HALLSPEAK_IP)
    rtc_start = os.environ.get("RTC_PORT_START", DEFAULT_RTC_PORT_START)
    rtc_end = os.environ.get("RTC_PORT_END", DEFAULT_RTC_PORT_END)
    allow_ssh = os.environ.get("HALLSPEAK_ALLOW_SSH", "0") == "1"
    disable_wifi = os.environ.get("HALLSPEAK_DISABLE_WIFI", "0") == "1"

    user: Optional[DesktopUser] = resolve_desktop_user()
    uid = user.uid if user else 1000
    gid = user.gid if user else 1000
    app_user = user.name if user else "root"

    print("==> Ensuring required packages")
    ensure_apt_packages(["ufw", "qrencode", "zenity", "python3", *laptop_driver.extra_packages])

    print("==> Syncing /opt/hallspeak files and systemd units")
    root = bundle_root()
    conf_dir = root / "scripts" / "config"
    sync_app_bundle(app_dir, root)

    stack_changed = False
    if write_if_changed(app_dir / "compose.yaml", (conf_dir / "compose.yaml").read_text(encoding="utf-8")):
        stack_changed = True

    for unit_name in (
        "hallspeak.service",
        "hallspeak-address-refresh.service",
        "hallspeak-address-refresh.path",
    ):
        write_if_changed(
            Path("/etc/systemd/system") / unit_name,
            (conf_dir / unit_name).read_text(encoding="utf-8"),
        )

    env_template = (conf_dir / "env.kit").read_text(encoding="utf-8")
    env_rendered = re.sub(r"^PUBLIC_ADDRESS=.*$", f"PUBLIC_ADDRESS={hallspeak_ip}", env_template, flags=re.MULTILINE)
    env_rendered = re.sub(
        r"^MEDIA_MAX_WORKERS=.*$", f"MEDIA_MAX_WORKERS={max_workers}", env_rendered, flags=re.MULTILINE
    )
    env_rendered = re.sub(r"^PUID=.*$", f"PUID={uid}", env_rendered, flags=re.MULTILINE)
    env_rendered = re.sub(r"^PGID=.*$", f"PGID={gid}", env_rendered, flags=re.MULTILINE)
    if write_if_changed(app_dir / ".env", env_rendered):
        stack_changed = True

    caddy_rendered = (conf_dir / "Caddyfile.kit").read_text(encoding="utf-8").replace("10.10.10.10", hallspeak_ip)
    if write_if_changed(app_dir / "Caddyfile", caddy_rendered):
        stack_changed = True

    if user is not None:
        for top_item in (app_dir, app_dir / ".env", app_dir / "Caddyfile", app_dir / "compose.yaml"):
            if top_item.exists():
                os.chown(top_item, user.uid, user.gid)
        for subdir in ("hallspeak_kit", "hardware", "scripts", "desktop", "data"):
            chown_recursive(app_dir / subdir, user.uid, user.gid)
        install_desktop_launchers(app_dir, user)

    laptop_driver.harden_hook(app_user, uid)
    _strip_legacy_hallspeak_lan_host()

    print("==> Disabling lid-close/idle suspend and arming persistent journald (200M cap)")
    subprocess.run(
        ["systemctl", "mask", "sleep.target", "suspend.target", "hibernate.target", "hybrid-sleep.target"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    nosleep_txt = (
        "[Login]\n"
        "HandleLidSwitch=ignore\n"
        "HandleLidSwitchExternalPower=ignore\n"
        "HandleLidSwitchDocked=ignore\n"
        "IdleAction=ignore\n"
    )
    if write_if_changed(Path("/etc/systemd/logind.conf.d/99-hallspeak-nosleep.conf"), nosleep_txt):
        res = subprocess.run(
            ["systemctl", "kill", "-s", "HUP", "systemd-logind"],
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if res.returncode != 0:
            subprocess.run(["systemctl", "restart", "systemd-logind"], check=False)

    Path("/var/log/journal").mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["systemd-tmpfiles", "--create", "--prefix", "/var/log/journal"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if write_if_changed(
        Path("/etc/systemd/journald.conf.d/99-hallspeak-persist.conf"),
        "[Journal]\nStorage=persistent\nSystemMaxUse=200M\n",
    ):
        subprocess.run(["systemctl", "restart", "systemd-journald"], check=True)

    print("==> Applying kernel network & IPv6 sysctls")
    sysctl_txt = (
        "net.core.rmem_max = 26214400\n"
        "net.core.wmem_max = 26214400\n"
        "net.core.netdev_max_backlog = 5000\n"
        "net.ipv4.udp_mem = 65536 131072 262144\n"
        "net.ipv4.ip_local_port_range = 1024 65535\n"
        "net.ipv4.ip_forward = 0\n"
        "net.ipv6.conf.all.disable_ipv6 = 1\n"
        "net.ipv6.conf.default.disable_ipv6 = 1\n"
    )
    write_if_changed(Path("/etc/sysctl.d/99-hallspeak.conf"), sysctl_txt)
    subprocess.run(["sysctl", "-p", "/etc/sysctl.d/99-hallspeak.conf"], stdout=subprocess.DEVNULL, check=True)

    print(f"==> Converging UFW firewall (80, 443, {rtc_start}-{rtc_end})")
    _converge_ufw(rtc_start, rtc_end, allow_ssh)

    print("==> Converging background services and radios")
    for unit_group in (
        ["hallspeak-address-refresh.path", "hallspeak-address-refresh.service"],
        ["bluetooth.service"],
        ["cups.service", "cups.socket", "cups-browsed.service"],
        ["avahi-daemon.service", "avahi-daemon.socket"],
        ["unattended-upgrades.service"],
        ["apt-daily.timer", "apt-daily-upgrade.timer"],
    ):
        subprocess.run(["systemctl", "disable", "--now", *unit_group], stderr=subprocess.DEVNULL, check=False)

    if allow_ssh:
        subprocess.run(["systemctl", "enable", "--now", "ssh.service"], stderr=subprocess.DEVNULL, check=False)
    else:
        subprocess.run(["systemctl", "disable", "--now", "ssh.service"], stderr=subprocess.DEVNULL, check=False)

    subprocess.run(["rfkill", "block", "bluetooth"], stderr=subprocess.DEVNULL, check=False)
    if disable_wifi:
        subprocess.run(["nmcli", "radio", "wifi", "off"], stderr=subprocess.DEVNULL, check=False)
        subprocess.run(["rfkill", "block", "wifi"], stderr=subprocess.DEVNULL, check=False)
    else:
        subprocess.run(["rfkill", "unblock", "wifi"], stderr=subprocess.DEVNULL, check=False)
        subprocess.run(["rfkill", "unblock", "wlan"], stderr=subprocess.DEVNULL, check=False)
        subprocess.run(["nmcli", "radio", "wifi", "on"], stderr=subprocess.DEVNULL, check=False)

    print(f"==> Converging wired Ethernet static IP ({hallspeak_ip}/24)")
    _converge_wired_ethernet(hallspeak_ip)

    print("==> Ensuring Docker & Hallspeak services are running")
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(
        ["systemctl", "unmask", "docker.service", "docker.socket", "hallspeak.service"],
        stderr=subprocess.DEVNULL,
        check=False,
    )
    subprocess.run(["systemctl", "enable", "--now", "docker.service"], check=True)

    ver = get_env_kv(app_dir / ".env", "HALLSPEAK_VERSION") or DEFAULT_HALLSPEAK_VERSION
    if not _have_cached_images(ver):
        print("==> Required Docker images missing locally; pulling...")
        pull_env = os.environ.copy()
        pull_env["COMPOSE_PROJECT_NAME"] = "hallspeak"
        subprocess.run(["docker", "compose", "--env-file", ".env", "pull"], cwd=str(app_dir), env=pull_env, check=True)

    subprocess.run(["systemctl", "enable", "hallspeak.service"], check=True)
    running_h = subprocess.run(
        ["docker", "ps", "--filter", "name=^/hallspeak$", "--filter", "status=running", "-q"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    running_c = subprocess.run(
        ["docker", "ps", "--filter", "name=^/hallspeak-caddy$", "--filter", "status=running", "-q"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()

    if stack_changed or not running_h or not running_c:
        up_env = os.environ.copy()
        up_env["COMPOSE_PROJECT_NAME"] = "hallspeak"
        subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(app_dir / "compose.yaml"),
                "--env-file",
                str(app_dir / ".env"),
                "up",
                "-d",
                "--force-recreate",
                "--remove-orphans",
            ],
            cwd=str(app_dir),
            env=up_env,
            check=True,
        )

    subprocess.run(["systemctl", "start", "hallspeak.service"], check=True)

    if not _wait_for_local_https_ready(15):
        print("Warning: https://127.0.0.1/api/version did not respond within 15s. Container status:", file=sys.stderr)
        subprocess.run(["docker", "ps", "-a"], stderr=sys.stderr, check=False)
        subprocess.run(["docker", "logs", "--tail", "25", "hallspeak"], stderr=sys.stderr, check=False)
        subprocess.run(["docker", "logs", "--tail", "25", "hallspeak-caddy"], stderr=sys.stderr, check=False)
        raise SystemExit(1)

    wifi_msg = (
        "DISABLED (event lockdown)"
        if disable_wifi
        else "ENABLED (debug mode; set HALLSPEAK_DISABLE_WIFI=1 to lock down)"
    )
    print(
        f"\nLaptop ({laptop_driver.driver_name}) configuration converged and verified.\n"
        f"- Hallspeak Admin ready at https://{hallspeak_ip}/admin (and https://127.0.0.1/admin)\n"
        f"- Ethernet pinned to {hallspeak_ip}/24 (active with or without cable; does not hijack Wi-Fi route)\n"
        f"- Wi-Fi: {wifi_msg}\n"
        '- Desktop shortcuts ready: "Hallspeak Admin" and "Guest QR Code"'
    )
