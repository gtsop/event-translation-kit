# Step 2 — GL.iNet GL-AR750

The AR750 runs OpenWrt with SSH enabled, so `configure-ar750.sh` configures everything over SSH via `uci` — no `WAN` internet connection or LuCI install required.

## 1. Factory reset

1. Power the GL-AR750 via its **5V / 2A Micro-USB** port (`WAN` empty) and wait ~1 minute until fully booted. Do not hold Reset during power-on (that enters U-Boot recovery).
2. Hold the bottom **Reset** button for ~10 seconds until the power LED shifts from slow blinking to rapid blinking (~4 Hz), then release.
3. Wait ~1–2 minutes for it to reboot to `192.168.8.1`.

## 2. Set initial admin password

Dropbear blocks SSH login until a password is set on first boot:

1. Plug an Ethernet cable from the X201 into **`LAN1`** on the AR750 (leave `WAN` empty).
2. On the X201, add the temporary `192.168.8.x` setup IP:
   ```sh
   cd ~/event-translation-kit/scripts
   sudo ./setup-lan-ip.sh ar750
   ```
3. Open **`http://192.168.8.1`**, choose a language, and set an admin password.

## 3. Apply configuration via SSH

From `~/event-translation-kit/scripts` on the X201, run:

```sh
sudo ./configure-ar750.sh
```

Enter the admin password you set in §2 when `ssh` prompts for `root@192.168.8.1`.

`configure-ar750.sh` is idempotent (re-running it later finds the router at `10.10.10.1` automatically) and configures:

- **Wireless & repeater**: disables 2.4 GHz, 5 GHz, guest Wi‑Fi, and repeater auto-scan (`wifi down`).
- **Services & side switch**: disables GoodCloud, DDNS, UPnP, VPNs, and sets the physical toggle switch to no function.
- **Offline `dnsmasq` & IPv6**: enables `noresolv=1` (`<1 ms` `NXDOMAIN` for phone connectivity checks when `WAN` is empty) and `boguspriv=1`, and disables IPv6 RA/DHCPv6.
- **LAN & DHCP**: switches LAN to `10.10.10.1/24` with DHCP range `10.10.10.50–250` (`2h` lease), removes the temporary `192.168.8.100/24` IP from the X201, and verifies `10.10.10.1` responds to ping.

Unplug `LAN1` once the script reports `GL-AR750 configured and verified at 10.10.10.1`.
