# Step 2 — GL.iNet GL-AR750

`configure-ar750.sh` handles the entire AR750 setup headlessly from the X201 terminal — optional factory reset, first-boot language/password initialization, firmware download & SHA-256 verification over X201 Wi‑Fi, SSH `sysupgrade`, and all OpenWrt `uci` settings. No browser and no `WAN` cable are needed.

## 1. Connect to the X201

1. Power the GL-AR750 via its **5V / 2A Micro-USB** port (`WAN` empty) and wait ~1 minute until booted.
   - **Brand-new unit**: already factory-fresh (`192.168.8.1`).
   - **Previously used unit (password known)**: pass `--reset` in §2 to wipe `/overlay` programmatically.
   - **Previously used unit (locked out / forgotten password)**: while booted, hold the bottom **Reset** button for ~10 seconds until the power LED blinks rapidly (~4 Hz), release, and wait ~1–2 minutes to reboot. *(Do not hold Reset during power-on; that enters U-Boot recovery.)*
2. Plug an Ethernet cable from the X201 into **`LAN1`** on the AR750 (leave `WAN` empty).

## 2. Run headless setup

With the X201 connected to home/office Wi‑Fi (so it can fetch the ~15 MB firmware image from GL.iNet), run:

```sh
cd ~/event-translation-kit/scripts
sudo ./configure-ar750.sh            # brand-new or reset unit (or re-run on 10.10.10.1)
sudo ./configure-ar750.sh --reset    # wipe /overlay first if reusing an initialized unit
```

Prompted in the terminal, set a new AR750 admin password (≥8 characters) — or enter the current password if the unit is already initialized.

`configure-ar750.sh` is idempotent (pass `--skip-update` to skip the firmware check) and performs:

- **Programmatic reset (`--reset`)**: wipes `/overlay` via `sysupgrade -n` (when updating firmware, in one reboot) or `firstboot -y && reboot` (when firmware is already current); skipped automatically if already factory-fresh.
- **First-boot init**: detects uninitialized `4.x` (`/rpc` `ui.init`) or `3.x` (`/cgi-bin/api/router/initpwd`) state, sets language to English, sets the `root` password, and enables Dropbear SSH.
- **Firmware**: checks `/etc/glversion` against GL.iNet's latest `ar750` stable release, verifies SHA-256 on both the X201 and the router, validates with `sysupgrade -T`, and flashes if older.
- **Wireless & services**: disables 2.4 GHz, 5 GHz, guest Wi‑Fi, repeater auto-scan, GoodCloud, DDNS, UPnP, VPNs, and sets the physical side switch to no function.
- **Offline `dnsmasq` & IPv6**: enables `noresolv=1` (`<1 ms` `NXDOMAIN` for phone connectivity checks when `WAN` is empty) and `boguspriv=1`, and disables IPv6 RA/DHCPv6.
- **LAN & DHCP**: switches LAN to `10.10.10.1/24` with DHCP range `10.10.10.50–250` (`2h` lease), strips the temporary `192.168.8.100/24` setup IP from the X201, and verifies over SSH at `10.10.10.1` that `dnsmasq` generated the `10.10.10.50` DHCP range.

Unplug `LAN1` once the script reports `GL-AR750 initialized, updated, configured, and verified at 10.10.10.1`.
