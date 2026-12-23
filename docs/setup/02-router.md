# Step 2: Router

## Supported hardware

- **GL.iNet GL-AR750** (`hardware/router/ar750`)

Select **Router** in `sudo ./kit.sh` and press `f` (or press `x` in `kit.sh` to factory-reset an already initialized router first). You can also run `configure-router.sh` directly from the terminal. No browser and no `WAN` cable are needed.

## 1. Connect the router to the laptop

1. Power the router (`WAN` empty) and wait ~1 minute until booted.
   - **Brand-new unit**: already factory-fresh.
   - **Previously used unit (password known)**: press `x` in `kit.sh` (or pass `--reset` below) to wipe `/overlay` programmatically.
   - **Previously used unit (locked out / forgotten password)**: perform a physical factory reset while booted.
   - *GL-AR750 note*: power via its **5V / 2A Micro-USB** port; for a physical reset, hold the bottom **Reset** button for ~10 seconds while booted until the LED blinks rapidly (~4 Hz), release, and wait ~1–2 minutes (holding Reset during power-on enters U-Boot recovery instead).
2. Plug an Ethernet cable from the laptop into the router's LAN port (`LAN1` on the GL-AR750; leave `WAN` empty).

## 2. Run headless router setup

With the laptop connected to home/office Wi‑Fi (so the driver can fetch and cache the latest router firmware), either select **Router** in `sudo ./kit.sh` and press `f`, or run directly:

```sh
cd ~/event-translation-kit/scripts
sudo ./configure-router.sh            # brand-new, physically reset, or already on 10.10.10.1
sudo ./configure-router.sh --reset    # wipe /overlay first if reusing an initialized unit
```

Prompted in the terminal, set a new router admin password (≥8 characters), or enter the current password if the unit is already initialized.

`configure-router.sh` is idempotent (pass `--skip-update` to skip the firmware check); for `ar750` it performs:

- **Programmatic reset (`--reset`)**: wipes `/overlay` via `sysupgrade -n` (when updating firmware, in one reboot) or `firstboot -y && reboot` (when firmware is already current); skipped automatically if already factory-fresh.
- **First-boot init**: detects uninitialized HTTP state, sets language to English, sets the `root` password, and enables SSH.
- **Firmware**: checks installed version against the vendor's latest stable release, verifies SHA-256 on both the laptop and the router, validates with `sysupgrade -T`, and flashes if older.
- **Wireless & services**: disables 2.4 GHz, 5 GHz, guest Wi‑Fi, repeater auto-scan, cloud, DDNS, UPnP, VPNs, and sets any physical mode toggle switch to no function.
- **Offline `dnsmasq` & IPv6**: enables `noresolv=1` (`<1 ms` `NXDOMAIN` for phone connectivity checks when `WAN` is empty) and `boguspriv=1`, and disables IPv6 RA/DHCPv6.
- **LAN & DHCP**: switches LAN to `10.10.10.1/24` with DHCP range `10.10.10.50–250` (`2h` lease), strips the temporary setup IP from the laptop, and verifies over SSH at `10.10.10.1` that `dnsmasq` generated the `10.10.10.50` DHCP range.

Unplug the Ethernet cable once the script reports verification complete at `10.10.10.1`.
