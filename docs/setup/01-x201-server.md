# Step 1 — Set up the ThinkPad X201

Put the router, switch, and access point aside for now. Set up the **ThinkPad X201** first while it is connected to your normal home or office internet (Ethernet or Wi‑Fi), because it needs internet access once to install Ubuntu packages and pull the Hallspeak and Caddy Docker images.

## 1. Install OS and Hallspeak

1. Install **Xubuntu 22.04 LTS or 24.04 LTS (64-bit)** onto the X201's internal SSD (or a dedicated USB 3/2 flash drive — see [`x201-usb/`](https://github.com/gtsop/event-translation-kit/tree/master/x201-usb) if booting from USB).
   - Create a single user account (e.g. `operator`) with a password.
2. Check the BIOS while booting (`F1` on X201):
   - Make sure the system date and time are accurate. If the X201 loses the date when unplugged from wall power, **replace the CR2032 CMOS coin battery** under the keyboard/palmrest now — an inaccurate clock on an offline network causes every phone to reject HTTPS certificates.
3. Boot into Xubuntu, connect to your home/office internet, copy this repository onto the laptop, and run the base installer:
   ```sh
   cd hallspeak/x201-usb
   sudo ./install.sh
   ```
   Wait until `docker compose pull` finishes downloading `ghcr.io/simon-vajda/hallspeak` and `caddy:2`.

## 2. Apply the field-kit configuration and lock down the laptop

Still connected to the internet (so `apt-get` can install `ufw`, `qrencode`, `zenity`, and `lm-sensors`), run:

```sh
cd ../kit/setup/files
sudo ./harden.sh
```

At the very end of `harden.sh`, your home internet connection will drop — that is normal, because the script switches the X201's wired Ethernet port to its permanent static IP (`10.10.10.10/24`) and turns off Wi‑Fi.

### What `harden.sh` configures

- **Hallspeak & Caddy (`/opt/hallspeak/.env` and `/opt/hallspeak/Caddyfile`)**:
  - `PUBLIC_ADDRESS=10.10.10.10` and `HALLSPEAK_STATIC_CONFIG=1` (prevents boot scripts from overwriting the IP or Caddyfile)
  - `HOST=127.0.0.1` (Hallspeak's unencrypted port `3000` only listens on loopback, never on the LAN)
  - `MEDIA_MAX_WORKERS=1` and empty `MEDIA_STUN_URL=` (no external STUN queries while offline)
  - Caddy listens on `:443` (HTTPS for admin/interpreter) and `:80` (plain HTTP option for guest phones)
- **Desktop icons**:
  - **Hallspeak Admin** — opens `https://10.10.10.10/` in Firefox
  - **Guest QR Code** — pops up a box asking for the Event PIN and saves a warning-free `http://10.10.10.10/events/<PIN>` QR image on the Desktop
- **Laptop power & sleep**:
  - Disables suspend/hibernate and ignores closing the laptop lid (`HandleLidSwitch=ignore`), so closing the X201 lid on an event table never kills a live broadcast.
  - Also open **Applications → Settings → Power Manager → Display** in XFCE and switch **Display power management** off if you want the screen to stay awake as a booth monitor.
- **Security & radio cleanup**:
  - Enables `ufw` allowing **only** `80/tcp`, `443/tcp`, and `44400-44401/tcp+udp`
  - Disables Wi‑Fi, Bluetooth, SSH (`port 22`), Cups printing, Avahi, and background `apt` timers

## 3. Check thermals and audio hardware

1. Run `sensors` in a terminal once. An X201 has a 2010 Core i5; if idle CPU temperatures sit above ~60 °C, blow dust out of the left-side heatsink vent or apply fresh thermal paste before putting it into service.
2. Plug in the **USB headset** you plan to pack in the kit, open **PulseAudio Volume Control** (or XFCE Sound Settings), and set the USB headset as the default input/output. Avoid the X201's built-in palmrest microphone — it sits directly above the cooling fan.

## 4. Label and set aside

Put a small label on the X201 (and on its 20V barrel/slim-tip charger):
- **`X201 Server (10.10.10.10) → Switch Port 2`**

Shut the X201 down (`sudo poweroff`) and move on to [Step 2 — GL-AR750](02-ar750-router.md).
