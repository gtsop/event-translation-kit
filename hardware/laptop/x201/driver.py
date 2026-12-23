"""Lenovo ThinkPad X201 laptop hardware driver."""

from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
from typing import ClassVar, List, Tuple

from hardware.base import CheckItem, LaptopDriver


def _dpkg_installed(pkg: str) -> bool:
    proc = subprocess.run(
        ["dpkg-query", "-W", "-f=${Status}", pkg],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "install ok installed"


class X201LaptopDriver(LaptopDriver):
    """Hardware driver for the Lenovo ThinkPad X201 server laptop."""

    driver_id: ClassVar[str] = "x201"
    driver_name: ClassVar[str] = "Lenovo ThinkPad X201"
    power_spec: ClassVar[str] = "20V Lenovo barrel"
    media_max_workers: ClassVar[int] = 1
    extra_packages: ClassVar[Tuple[str, ...]] = ("lm-sensors",)

    def install_hook(self, app_user: str, uid: int) -> None:
        return None

    def harden_hook(self, app_user: str, uid: int) -> None:
        if app_user == "root":
            return
        self.run_bash_helper("ops.sh", ["harden-xfce", app_user, str(uid)], check=False)

    def collect_diagnostics(self) -> str:
        proc = self.run_bash_helper("ops.sh", ["diagnostics"], check=False, capture_output=True)
        return str(proc.stdout or "")

    def check(self) -> List[CheckItem]:
        results: List[CheckItem] = []

        if _dpkg_installed("lm-sensors"):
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
                            fixable=False,
                        )
                    )
                else:
                    results.append(
                        CheckItem(
                            "OK",
                            "CPU thermals",
                            f"{max_temp:.1f} C (lm-sensors installed)",
                            fixable=False,
                        )
                    )
            else:
                results.append(
                    CheckItem("OK", "Thermal monitoring", "lm-sensors installed", fixable=False)
                )
        else:
            results.append(
                CheckItem("FAIL", "Thermal monitoring", "lm-sensors package missing", fixable=True)
            )

        now = dt.datetime.now().astimezone()
        if now.year < 2025:
            results.append(
                CheckItem(
                    "FAIL",
                    "RTC / CMOS clock",
                    f"System year is {now.year} (check BIOS clock & CR2032 battery)",
                    fixable=False,
                )
            )
        else:
            results.append(
                CheckItem(
                    "OK",
                    "RTC / CMOS clock",
                    now.strftime("%Y-%m-%d %H:%M %Z"),
                    fixable=False,
                )
            )

        return results
