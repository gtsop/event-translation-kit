#!/usr/bin/env bash
# Hardware driver for Netgear GS305v3 5-port Gigabit unmanaged switch.

driver_switch_configure() {
  cat <<EOF
==> ${DRIVER_NAME} is an unmanaged Gigabit switch (no software configuration required).

Label the ports and power cord (${SWITCH_POWER_SPEC}):
  Port 1: 1: ROUTER
  Port 2: 2: LAPTOP
  Port 3: 3: WAP
  Port 4: 4: BOOTH (OPT)
  Port 5: 5: WAP 2 (OPT)
EOF
}
