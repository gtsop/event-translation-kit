"""Lenovo ThinkPad X201 laptop hardware driver."""

from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
from pathlib import Path
from typing import ClassVar, List, Tuple

from hardware.base import CheckItem, LaptopDriver, dpkg_installed


class X201LaptopDriver(LaptopDriver):
    driver_id: ClassVar[str] = "x201"
    driver_name: ClassVar[str] = "Lenovo ThinkPad X201"
    power_spec: ClassVar[str] = "20V Lenovo barrel"
    media_max_workers: ClassVar[int] = 1
    extra_packages: ClassVar[Tuple[str, ...]] = ("lm-sensors",)

    def harden_hook(self, app_user: str, uid: int) -> None:
        bus_sock = Path(f"/run/user/{uid}/bus")
        if app_user == "root" or not shutil.which("xfconf-query") or not bus_sock.is_socket():
            return
        prefix = [
            "sudo",
            "-u",
            app_user,
            "env",
            f"DBUS_SESSION_BUS_ADDRESS=unix:path={bus_sock}",
            "xfconf-query",
        ]
        settings = (
            ("xfce4-power-manager", "/xfce4-power-manager/logind-handle-lid-switch", "bool", "true"),
            ("xfce4-power-manager", "/xfce4-power-manager/lid-action-on-ac", "uint", "0"),
            ("xfce4-power-manager", "/xfce4-power-manager/lid-action-on-battery", "uint", "0"),
            ("xfce4-power-manager", "/xfce4-power-manager/lock-screen-suspend-hibernate", "bool", "false"),
            ("xfce4-screensaver", "/lock/enabled", "bool", "false"),
        )
        for channel, prop, vtype, val in settings:
            subprocess.run(
                [*prefix, "-c", channel, "-p", prop, "-n", "-t", vtype, "-s", val],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

    def collect_diagnostics(self) -> str:
        sections: List[str] = []

        def add_cmd(header: str, cmd: List[str], *, max_lines: int = 0, tail: bool = False) -> None:
            sections.append(f"--- {header} ---")
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            out = (proc.stdout or "").rstrip()
            if not out:
                sections.append("(no output)")
                return
            lines = out.splitlines()
            if max_lines > 0:
                lines = lines[-max_lines:] if tail else lines[:max_lines]
            sections.extend(lines)

        add_cmd("free -h", ["free", "-h"])
        if shutil.which("sensors"):
            add_cmd("sensors (ThinkPad X201 thermals)", ["sensors"])
        else:
            sections.extend(["--- sensors (ThinkPad X201 thermals) ---", "(lm-sensors not installed)"])
        add_cmd("block devices", ["lsblk", "-o", "NAME,SIZE,MODEL,ROTA,TYPE,MOUNTPOINT"])

        sections.append("--- SMART ---")
        if shutil.which("smartctl"):
            disks = sorted(
                p for pat in ("sd[a-z]", "nvme[0-9]n[0-9]") for p in Path("/dev").glob(pat) if p.is_block_device()
            )
            for disk in disks:
                sections.append(f"# {disk}")
                for flag, cap in (("-H", 0), ("-A", 40)):
                    proc = subprocess.run(["smartctl", flag, str(disk)], capture_output=True, text=True, check=False)
                    if proc.stdout:
                        lines = proc.stdout.rstrip().splitlines()
                        sections.extend(lines[:cap] if cap else lines)
        else:
            sections.append("Install with: apt-get install -y smartmontools")

        add_cmd("dmesg -T (last 80 lines)", ["dmesg", "-T"], max_lines=80, tail=True)
        return "\n".join(sections) + "\n"

    def check(self) -> List[CheckItem]:
        results: List[CheckItem] = []

        if dpkg_installed("lm-sensors"):
            max_temp: float | None = None
            if shutil.which("sensors"):
                proc = subprocess.run(["sensors"], capture_output=True, text=True, check=False)
                for line in proc.stdout.splitlines():
                    if re.search(r"(Core\s+\d+:|temp1:)", line):
                        for match in re.finditer(r"\+(\d+(?:\.\d+)?)°C", line):
                            val = float(match.group(1))
                            if max_temp is None or val > max_temp:
                                max_temp = val
            if max_temp is not None:
                if max_temp >= 80.0:
                    results.append(
                        CheckItem(
                            "WARN",
                            "CPU thermals",
                            f"{max_temp:.1f} C (above 80 C; clean heatsink or repaste)",
                        )
                    )
                else:
                    results.append(
                        CheckItem("OK", "CPU thermals", f"{max_temp:.1f} C (lm-sensors installed)")
                    )
            else:
                results.append(CheckItem("OK", "Thermal monitoring", "lm-sensors installed"))
        else:
            results.append(CheckItem("FAIL", "Thermal monitoring", "lm-sensors package missing", fixable=True))

        now = dt.datetime.now().astimezone()
        if now.year < 2025:
            results.append(
                CheckItem(
                    "FAIL",
                    "RTC / CMOS clock",
                    f"System year is {now.year} (check BIOS clock & CR2032 battery)",
                )
            )
        else:
            results.append(CheckItem("OK", "RTC / CMOS clock", now.strftime("%Y-%m-%d %H:%M %Z")))

        return results
