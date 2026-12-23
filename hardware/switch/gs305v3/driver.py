"""Netgear GS305v3 unmanaged Gigabit switch hardware driver."""

from __future__ import annotations

import os
import sys
from typing import ClassVar, List

from hardware.base import (
    CheckItem,
    SwitchDriver,
    detect_ethernet_device,
    has_carrier,
    read_sysfs_net,
)


class Gs305v3SwitchDriver(SwitchDriver):
    """Hardware driver for the Netgear GS305v3 5-port Gigabit unmanaged switch."""

    driver_id: ClassVar[str] = "gs305v3"
    driver_name: ClassVar[str] = "Netgear GS305v3"
    power_spec: ClassVar[str] = "5V DC barrel"
    ports: ClassVar[int] = 5
    managed: ClassVar[bool] = False

    def check(self) -> List[CheckItem]:
        results: List[CheckItem] = []
        eth_dev = detect_ethernet_device()
        if eth_dev:
            if has_carrier(eth_dev):
                speed = read_sysfs_net(eth_dev, "speed", "unknown")
                duplex = read_sysfs_net(eth_dev, "duplex", "unknown")
                if speed == "1000":
                    results.append(
                        CheckItem(
                            "OK",
                            "Gigabit switch link",
                            f"{eth_dev} active at 1000 Mbps ({duplex} duplex)",
                            fixable=False,
                        )
                    )
                elif speed == "100":
                    results.append(
                        CheckItem(
                            "WARN",
                            "Switch link speed",
                            f"{eth_dev} linked at 100 Mbps (plugged directly into 100M router instead of Gigabit switch, or 2-pair cable)",
                            fixable=False,
                        )
                    )
                else:
                    results.append(
                        CheckItem(
                            "INFO",
                            "Switch link speed",
                            f"{eth_dev} active ({speed} Mbps)",
                            fixable=False,
                        )
                    )
            else:
                results.append(
                    CheckItem(
                        "WARN",
                        "Switch link",
                        f"No cable link on {eth_dev} (connect switch Port 2 to laptop and apply 5V power)",
                        fixable=False,
                    )
                )

        labels_ok = self.registry.get_state("SWITCH_LABELS_CONFIRMED") == "1" if self.registry else False
        if labels_ok:
            results.append(
                CheckItem(
                    "OK",
                    "Port & power labels",
                    "Marked verified (Ports 1-5 + 5V switch vs 12V WAP cords)",
                    fixable=False,
                )
            )
        else:
            results.append(
                CheckItem(
                    "WARN",
                    "Port & power labels",
                    "Not marked verified yet (run fix to review & confirm labels)",
                    fixable=True,
                )
            )

        return results

    def configure(self, *, interactive: bool = False) -> None:
        print(
            f"==> {self.driver_name} is an unmanaged Gigabit switch (no software configuration required).\n\n"
            f"Label the ports and power cord ({self.power_spec}):\n"
            "  Port 1: 1: ROUTER      (to router LAN port)\n"
            "  Port 2: 2: LAPTOP      (to laptop Ethernet port)\n"
            "  Port 3: 3: WAP         (to WAP Ethernet port)\n"
            "  Port 4: 4: BOOTH (OPT) (optional wired interpreter laptop)\n"
            "  Port 5: 5: WAP 2 (OPT) (optional 2nd WAP at 10.10.10.3)\n\n"
            f"Power warning: label the {self.power_spec} cord 'SWITCH ONLY (5V)' so it is never confused with a 12V WAP barrel plug."
        )

        if interactive and sys.stdin.isatty() and os.geteuid() == 0 and self.registry is not None:
            print()
            ans = input("Mark switch port, cable, and 5V power labels as completed? [y/N]: ").strip()
            if ans.lower().startswith("y"):
                self.registry.set_state("SWITCH_LABELS_CONFIRMED", "1")
                print(f"==> Recorded SWITCH_LABELS_CONFIRMED=1 in {self.registry.state_file}.")
