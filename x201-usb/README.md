# Hallspeak admin USB — ThinkPad X201

Boot the X201 from this USB stick and you get:

- a normal **desktop** (XFCE) to configure Wi‑Fi / open the browser
- **Hallspeak** running locally in Docker (auto-start)
- Firefox opening **https://hallspeak.local** after login so you can create events

Persistence is on the stick. Wipe event data when you want a clean hall.

Hallspeak does **not** ship a live ISO — you install a desktop OS onto the stick, then run `install.sh`.

## What you need

- ThinkPad X201 (amd64)
- USB stick ≥ **32 GB** (desktop + Docker images)
- Ethernet or Wi‑Fi for the first setup (image pull)

## 1. Install a desktop OS onto the USB

Prefer **Xubuntu 22.04 or 24.04 amd64** (XFCE — realistic on an X201). Ubuntu Desktop works but is heavier.

1. Download the Xubuntu amd64 ISO.
2. Boot the X201 from that ISO (F12 boot menu).
3. Install **onto the USB stick** (not the internal disk).
   - Whole stick as the target
   - Create a normal user (e.g. `hall`) with a password you will remember
4. Reboot from the USB, log into the desktop once, connect to the network.

**BIOS:** put USB HDD first in the boot order. Legacy BIOS is fine.

## 2. Run the appliance installer

Copy this `x201-usb` folder onto the machine (USB, scp, or clone), open a terminal:

```sh
cd x201-usb
sudo ./install.sh
```

That will:

- ensure XFCE + LightDM + Firefox (if you started from Server, it installs the desktop)
- enable **auto-login** for your user
- install Docker + Avahi (`hallspeak.local`)
- install `/opt/hallspeak` and pre-pull images
- add a **Desktop** shortcut and **autostart** that opens the admin UI
- start Hallspeak on boot

## 3. Use it in a hall

1. Plug USB into the X201 → boot → desktop (auto-login).
2. Connect Ethernet to the TL-WA1201 (preferred) or join Wi‑Fi from the desktop.
3. Firefox should open **https://hallspeak.local** (or double-click **Hallspeak Admin**).
4. Accept the certificate warning once → create the admin account → configure the event.
5. Guests/interpreter on phones use the same URL (or the LAN IP if `.local` fails on Android).

### Fresh hall (wipe admin + events, keep images)

```sh
sudo /opt/hallspeak/scripts/wipe-event-data.sh
```

## Layout

| Path | Role |
|------|------|
| Desktop → Hallspeak Admin | Opens the browser UI |
| `/opt/hallspeak/` | Compose, Caddy, scripts, `.env` |
| `/opt/hallspeak/data/` | DB / admin (persists on the stick) |
| `hallspeak.service` | Starts the server after Docker + network |

## Notes

- **amd64 only** — will not boot a Pi.
- X201 is old: stick to XFCE; avoid GNOME if you can.
- Audio RTC port **44400** (UDP+TCP) must reach phones on the same LAN as `PUBLIC_ADDRESS`.
- Mid-event DHCP change: `sudo systemctl restart hallspeak`.
