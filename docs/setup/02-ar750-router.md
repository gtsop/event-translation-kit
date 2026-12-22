# Step 2 — GL.iNet GL-AR750

`configure-ar750.sh` handles the entire AR750 setup headlessly from the X201 terminal — first-boot language/password initialization, firmware download & SHA-256 verification over X201 Wi‑Fi, SSH `sysupgrade`, and all OpenWrt `uci` settings. No browser and no `WAN` cable are needed.

## 1. Factory reset

1. Power the GL-AR750 via its **5V / 2A Micro-USB** port (`WAN` empty) and wait ~1 minute until fully booted. Do not hold Reset during power-on (that enters U-Boot recovery).
2. Hold the bottom **Reset** button for ~10 seconds until the power LED shifts from slow blinking to rapid blinking (~4 Hz), then release.
3. Wait ~1–2 minutes for it to finish rebooting.

## 2. Run headless setup from the X201

1. Plug an Ethernet cable from the X201 into **`LAN1`** on the AR750 (leave `WAN` empty).
2. With the X201 connected to home/office Wi‑Fi (so it can fetch the ~15 MB firmware image from GL.iNet), run:
   ```sh
   cd ~/event-translation-kit/scripts
   sudo ./configure-ar750.sh
   ```
3. Prompted once in the terminal, choose a new AR750 admin password (≥8 characters) — or enter the existing password if re-running on an already initialized router.

`configure-ar750.sh` is idempotent (safe to re-run at `192.168.8.1` or `10.10.10.1`; pass `--skip-update` to skip the firmware check) and performs:

- **First-boot init**: detects uninitialized `4.x` (`/rpc` `ui.init`) or `3.x` (`/cgi-bin/api/router/initpwd`) state, sets language to English, sets the `root` password, and enables Dropbear SSH (including automatically re-applying your password after a `3.x → 4.x` clean flash).
- **Firmware**: checks `/etc/glversion` against GL.iNet's latest `ar750` stable release, verifies SHA-256 on both the X201 and the router, validates with `sysupgrade -T`, and flashes if older.
- **Wireless & services**: disables 2.4 GHz, 5 GHz, guest Wi‑Fi, repeater auto-scan, GoodCloud, DDNS, UPnP, VPNs, and sets the physical side switch to no function.
- **Offline `dnsmasq` & IPv6**: enables `noresolv=1` (`<1 ms` `NXDOMAIN` for phone connectivity checks when `WAN` is empty) and `boguspriv=1`, and disables IPv6 RA/DHCPv6.
- **LAN & DHCP**: switches LAN to `10.10.10.1/24` with DHCP range `10.10.10.50–250` (`2h` lease), removes the temporary `192.168.8.100/24` setup IP from the X201, and verifies `10.10.10.1` responds to ping.

Unplug `LAN1` once the script reports `GL-AR750 initialized, updated, configured, and verified at 10.10.10.1`.
