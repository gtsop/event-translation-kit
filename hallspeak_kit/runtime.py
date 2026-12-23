"""Runtime lifecycle, desktop helpers, event wipe, and crash diagnostics."""

from __future__ import annotations

import datetime as dt
import http.client
import os
import platform
import pwd
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import List, Optional

from hardware.registry import HardwareRegistry

from .common import (
    DEFAULT_APP_DIR,
    DEFAULT_HALLSPEAK_IP,
    chown_recursive,
    get_env_kv,
    resolve_desktop_user,
    write_if_changed,
)
from .network import update_public_address_env


def _wait_https_api(seconds: int = 15) -> bool:
    ctx = ssl._create_unverified_context()
    for _ in range(seconds):
        try:
            conn = http.client.HTTPSConnection("127.0.0.1", 443, timeout=1.5, context=ctx)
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


def run_start_hallspeak(app_dir: Optional[Path] = None) -> int:
    """Boot entrypoint invoked by ``hallspeak.service`` to converge & launch Docker Compose."""
    target_dir = app_dir or Path(os.environ.get("HALLSPEAK_APP_DIR", str(DEFAULT_APP_DIR)))
    env_file = target_dir / ".env"
    (target_dir / "data").mkdir(parents=True, exist_ok=True)

    if not env_file.is_file():
        print(f"start-hallspeak: missing {env_file}; re-run install.py or harden.py", file=sys.stderr)
        return 1

    static_cfg = get_env_kv(env_file, "HALLSPEAK_STATIC_CONFIG")
    caddy_changed = False

    if static_cfg != "1":
        for _ in range(60):
            if update_public_address_env(env_file):
                break
            time.sleep(2)

        pub_ip = get_env_kv(env_file, "PUBLIC_ADDRESS")
        if not re.match(r"^\d+\.\d+\.\d+\.\d+$", pub_ip):
            print("start-hallspeak: PUBLIC_ADDRESS still unset; refusing to start", file=sys.stderr)
            return 1

        caddy_body = (
            "{\n"
            "\tauto_https disable_redirects\n"
            "\tlocal_certs\n"
            "}\n\n"
            f"https://127.0.0.1, https://{pub_ip} {{\n"
            "\ttls internal\n"
            "\treverse_proxy 127.0.0.1:3000\n"
            "}\n\n"
            f"http://127.0.0.1, http://{pub_ip} {{\n"
            "\treverse_proxy 127.0.0.1:3000\n"
            "}\n"
        )
        caddy_changed = write_if_changed(target_dir / "Caddyfile", caddy_body)
    else:
        if not get_env_kv(env_file, "PUBLIC_ADDRESS"):
            print(
                f"start-hallspeak: HALLSPEAK_STATIC_CONFIG=1 set, but PUBLIC_ADDRESS is empty in {env_file}",
                file=sys.stderr,
            )
            return 1

    project_name = "hallspeak"
    for cname in ("hallspeak", "hallspeak-caddy"):
        proc = subprocess.run(
            ["docker", "inspect", "-f", '{{ index .Config.Labels "com.docker.compose.project" }}', cname],
            capture_output=True,
            text=True,
            check=False,
        )
        proj = proc.stdout.strip()
        if proc.returncode == 0 and proj and proj != project_name:
            print(f"start-hallspeak: removing conflicting container {cname} from project {proj!r}")
            subprocess.run(["docker", "rm", "-f", cname], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

    cmd = [
        "docker",
        "compose",
        "-f",
        str(target_dir / "compose.yaml"),
        "--env-file",
        str(env_file),
        "up",
        "-d",
    ]
    if caddy_changed:
        cmd.append("--force-recreate")
    cmd.append("--remove-orphans")

    env = os.environ.copy()
    env["COMPOSE_PROJECT_NAME"] = project_name
    os.chdir(target_dir)
    os.execvpe("docker", cmd, env)
    return 0


def run_wipe_event_data(app_dir: Optional[Path] = None) -> int:
    """Wipe ``/opt/hallspeak/data`` (SQLite DB + admin credentials) while keeping Docker images."""
    target_dir = app_dir or Path(os.environ.get("HALLSPEAK_APP_DIR", str(DEFAULT_APP_DIR)))
    data_dir = target_dir / "data"
    env_file = target_dir / ".env"
    compose_file = target_dir / "compose.yaml"

    if not compose_file.is_file() or not env_file.is_file():
        print(f"Error: {target_dir} is not initialized yet. Run 'sudo ./install.py' first.", file=sys.stderr)
        return 1

    ip_addr = get_env_kv(env_file, "PUBLIC_ADDRESS") or DEFAULT_HALLSPEAK_IP
    puid_str = get_env_kv(env_file, "PUID")
    pgid_str = get_env_kv(env_file, "PGID")
    if puid_str.isdigit() and pgid_str.isdigit():
        puid, pgid = int(puid_str), int(pgid_str)
    else:
        st = target_dir.stat()
        puid, pgid = st.st_uid, st.st_gid

    print("Stopping Hallspeak...")
    subprocess.run(["systemctl", "stop", "hallspeak.service"], stderr=subprocess.DEVNULL, check=False)
    env = os.environ.copy()
    env["COMPOSE_PROJECT_NAME"] = "hallspeak"
    subprocess.run(
        ["docker", "compose", "-f", str(compose_file), "--env-file", str(env_file), "down"],
        env=env,
        check=False,
    )

    print(f"Resetting {data_dir}...")
    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chown(data_dir, puid, pgid)
    except OSError:
        pass

    print("Starting Hallspeak (setup wizard open again)...")
    subprocess.run(["systemctl", "restart", "hallspeak.service"], check=True)
    _wait_https_api(15)
    print(f"Done. Open https://{ip_addr}/admin to create the admin account.")
    return 0


def _drop_sudo_for_desktop_script(script_path: str, args: List[str], hint_name: str) -> None:
    if os.geteuid() != 0:
        return
    sudo_user = os.environ.get("SUDO_USER", "").strip()
    if sudo_user and sudo_user != "root":
        pw = pwd.getpwnam(sudo_user)
        dbus = os.environ.get("DBUS_SESSION_BUS_ADDRESS") or f"unix:path=/run/user/{pw.pw_uid}/bus"
        os.execvp(
            "sudo",
            [
                "sudo",
                "-u",
                sudo_user,
                "-H",
                "env",
                f"DISPLAY={os.environ.get('DISPLAY', ':0')}",
                f"XAUTHORITY={os.environ.get('XAUTHORITY', '')}",
                f"DBUS_SESSION_BUS_ADDRESS={dbus}",
                sys.executable,
                script_path,
                *args,
            ],
        )
    print(f"Run as the desktop user (without sudo): {hint_name}", file=sys.stderr)
    raise SystemExit(1)


def run_open_admin(script_path: str, args: List[str], *, wait: bool = False) -> int:
    """Open the Hallspeak `/admin` UI in Firefox."""
    _drop_sudo_for_desktop_script(script_path, args, "./open-admin.py")

    env_file = Path(os.environ.get("HALLSPEAK_ENV_FILE", "/opt/hallspeak/.env"))
    pinned_ip = get_env_kv(env_file, "PUBLIC_ADDRESS")
    browser = os.environ.get("HALLSPEAK_BROWSER", "firefox")

    if wait:
        _wait_https_api(15)

    explicit_url = os.environ.get("HALLSPEAK_ADMIN_URL", "")
    if explicit_url:
        url = explicit_url
    elif pinned_ip:
        addrs = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, check=False).stdout
        url = f"https://{pinned_ip}/admin" if f" {pinned_ip}/" in addrs else "https://127.0.0.1/admin"
    else:
        url = "https://127.0.0.1/admin"

    os.execvp(browser, [browser, "--new-window", url])
    return 0


def run_guest_qr(script_path: str, args: List[str]) -> int:
    """Prompt for the Event PIN via Zenity and generate a plain-HTTP guest QR code."""
    _drop_sudo_for_desktop_script(script_path, args, "./guest-qr.py")

    for cmd_name in ("zenity", "qrencode"):
        if not shutil.which(cmd_name):
            print(f"Error: {cmd_name!r} is not installed. Run 'sudo ./install.py' or 'sudo ./harden.py'.", file=sys.stderr)
            return 1

    env_file = Path(os.environ.get("HALLSPEAK_ENV_FILE", "/opt/hallspeak/.env"))
    server_ip = get_env_kv(env_file, "PUBLIC_ADDRESS") or DEFAULT_HALLSPEAK_IP

    zen = subprocess.run(
        [
            "zenity",
            "--entry",
            "--title=Create Guest QR Code",
            "--text=Enter the Event PIN shown in Hallspeak (digits only):",
            "--entry-text=",
        ],
        capture_output=True,
        text=True,
         stderr=subprocess.DEVNULL,
        check=False,
    )
    pin = re.sub(r"[\s-]+", "", zen.stdout)
    if not pin:
        return 0

    if not re.match(r"^\d{4,12}$", pin):
        subprocess.run(
            [
                "zenity",
                "--error",
                "--title=Invalid PIN",
                "--text=Please enter only the digits of the Event PIN.",
            ],
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return 1

    out_dir = Path.home() / "Desktop"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"Guest-QR-{pin}.png"
    url = f"http://{server_ip}/events/{pin}"

    fd, tmp_png = tempfile.mkstemp(dir=str(out_dir), prefix=f".Guest-QR-{pin}.", suffix=".png")
    os.close(fd)
    try:
        subprocess.run(["qrencode", "-s", "14", "-m", "4", "-o", tmp_png, url], check=True)
        os.chmod(tmp_png, 0o644)
        os.replace(tmp_png, out_file)
    finally:
        if os.path.exists(tmp_png):
            os.unlink(tmp_png)

    subprocess.Popen(
        ["xdg-open", str(out_file)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return 0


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


def run_debug_crash(*, setup_only: bool = False, cli_laptop: Optional[str] = None, prog_name: str = "./debug-crash.py") -> int:
    """Arm persistent journald and collect kernel/hardware crash evidence."""
    if setup_only:
        print(ensure_persistent_journal())
        subprocess.run(["journalctl", "--list-boots"], stderr=subprocess.DEVNULL, check=False)
        return 0

    registry = HardwareRegistry()
    model = registry.ensure_category_model("laptop", cli_laptop, auto_yes=True)
    laptop_driver = registry.get_laptop_driver(model)

    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(os.environ.get("CRASH_REPORT_DIR", f"/var/tmp/hallspeak-crash-{stamp}"))
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "report.txt"
    report_lines: List[str] = []

    def log(msg: str) -> None:
        print(msg)
        report_lines.append(msg)

    def section(title: str) -> None:
        log("")
        log("=" * 80)
        log(title)
        log("=" * 80)

    uptime_out = subprocess.run(["uptime"], capture_output=True, text=True, check=False).stdout.strip()
    section(f"Hallspeak laptop ({laptop_driver.driver_name}) crash debug: {stamp}")
    log(f"Hostname: {socket.gethostname()}")
    log(f"Laptop:   {laptop_driver.driver_name} ({model})")
    log(f"Kernel:   {platform.platform()}")
    log(f"Uptime:   {uptime_out}")

    section("1. Persistent journal (so the next panic survives reboot)")
    log(ensure_persistent_journal())
    log("Boots known to journalctl:")
    boots = subprocess.run(["journalctl", "--list-boots"], capture_output=True, text=True, check=False)
    log(boots.stdout.rstrip() if boots.returncode == 0 else "(journalctl --list-boots unavailable)")

    section("2. Previous boot: kernel log (Oops / BUG / panic / Call Trace)")
    kprev = subprocess.run(
        ["journalctl", "-k", "-b", "-1", "--no-pager"],
        capture_output=True,
        text=True,
        check=False,
    )
    if kprev.returncode == 0 and kprev.stdout.strip():
        kprev_file = out_dir / "kernel-prev-boot.log"
        kprev_file.write_text(kprev.stdout, encoding="utf-8")
        log(f"Wrote {kprev_file}")
        hit_re = re.compile(
            r"Oops:|BUG:|Kernel panic|Call Trace:|general protection|unable to handle|"
            r"watchdog: BUG|hung_task|Out of memory|oom-kill|mce:|Hardware Error"
        )
        hits = [
            f"{lineno}:{line}"
            for lineno, line in enumerate(kprev.stdout.splitlines(), start=1)
            if hit_re.search(line)
        ]
        if hits:
            (out_dir / "kernel-prev-boot-hits.txt").write_text("\n".join(hits) + "\n", encoding="utf-8")
            log("Matches:")
            for h in hits:
                log(h)
        else:
            log("No classic panic/Oops/MCE strings in previous-boot kernel log (hard freeze may not have flushed).")
    else:
        log("No previous boot in journal (-b -1). Either first boot after enabling persist, or journal was volatile.")

    section("3. Previous boot: priority err and above")
    eprev = subprocess.run(
        ["journalctl", "-b", "-1", "-p", "err..alert", "--no-pager"],
        capture_output=True,
        text=True,
        check=False,
    )
    if eprev.returncode == 0 and eprev.stdout.strip():
        eprev_file = out_dir / "err-prev-boot.log"
        eprev_file.write_text(eprev.stdout, encoding="utf-8")
        log(f"Wrote {eprev_file}")
    else:
        log("No previous-boot err journal.")

    section("4. Current boot: recent kernel errors")
    ecur = subprocess.run(
        ["journalctl", "-k", "-b", "0", "-p", "err..alert", "--no-pager"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    (out_dir / "err-current-boot.log").write_text(ecur, encoding="utf-8")
    if ecur.strip():
        log(ecur.rstrip())

    section("5. pstore (firmware/ramoops panic remnants across reboot)")
    pstore_dir = Path("/sys/fs/pstore")
    if pstore_dir.is_dir():
        ls_out = subprocess.run(["ls", "-la", str(pstore_dir)], capture_output=True, text=True, check=False).stdout
        (out_dir / "pstore-ls.txt").write_text(ls_out, encoding="utf-8")
        log(ls_out.rstrip())
        for item in sorted(pstore_dir.iterdir()):
            if item.is_file():
                shutil.copy2(item, out_dir / f"pstore-{item.name}")
                log(f"--- {item} ---")
                preview = "\n".join(item.read_text(encoding="utf-8", errors="replace").splitlines()[:80])
                log(preview)
    else:
        log("/sys/fs/pstore not present on this kernel/firmware.")

    section(f"6. Hardware diagnostics ({laptop_driver.driver_name})")
    diag_txt = laptop_driver.collect_diagnostics()
    (out_dir / "hardware.txt").write_text(diag_txt, encoding="utf-8")
    log(diag_txt.rstrip())

    section("7. Hallspeak / Docker quick status")
    status_parts: List[str] = []
    for st_cmd in (
        ["systemctl", "is-active", "hallspeak"],
        ["systemctl", "status", "hallspeak", "--no-pager", "-l"],
        ["docker", "ps", "-a"],
        ["ip", "-4", "addr", "show"],
        ["ip", "-4", "route"],
    ):
        res = subprocess.run(st_cmd, capture_output=True, text=True, check=False)
        if res.stdout:
            chunk = "\n".join(res.stdout.splitlines()[:40]) if "status" in st_cmd else res.stdout.rstrip()
            status_parts.append(chunk)
    status_txt = "\n".join(status_parts) + "\n"
    (out_dir / "hallspeak-status.txt").write_text(status_txt, encoding="utf-8")
    log(status_txt.rstrip())

    section("Done")
    log(f"Full bundle: {out_dir}")
    log(f"Summary:     {report_path}")
    log("")
    log("If the machine hard-froze with a dump on screen: photograph it before reboot.")
    log(f"After the next crash: sudo {prog_name}")

    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    desktop_user = resolve_desktop_user()
    if desktop_user and (desktop_user.home / "Desktop").is_dir():
        dest = desktop_user.home / "Desktop" / f"hallspeak-crash-{stamp}"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(out_dir, dest)
        chown_recursive(dest, desktop_user.uid, desktop_user.gid)
        print(f"Copied report to {dest}")

    print(f"\nCrash report written to: {out_dir}")
    return 0
