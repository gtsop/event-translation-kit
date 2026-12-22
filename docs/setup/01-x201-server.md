# Step 1 — ThinkPad X201

Connect the X201 to normal internet (Ethernet or Wi‑Fi) for initial OS package and Docker image downloads.

## 1. Install Xubuntu 24.04 LTS

1. Download Xubuntu 24.04 LTS 64-bit Desktop ([downloads page](https://xubuntu.org/download/) · [direct ISO](https://ubuntu.ipacct.com/xubuntu/24.04/release/xubuntu-24.04.5-desktop-amd64.iso)) and [SHA256SUMS](https://ubuntu.ipacct.com/xubuntu/24.04/release/SHA256SUMS), then verify and write to an installer USB drive (`/dev/sdX`):
   ```sh
   sha256sum -c SHA256SUMS --ignore-missing
   sudo dd if=xubuntu-24.04.5-desktop-amd64.iso of=/dev/sdX bs=4M status=progress oflag=sync
   ```
2. Boot the X201 from the installer (`F12`), choose the **Desktop** install onto the **internal SSD**, create one user account (e.g. `operator`), and remove the installer drive when prompted at reboot.
3. Enter BIOS on reboot (`F1`) and check the date/time. If the X201 loses time when unplugged from AC power, replace the **CR2032 CMOS battery** under the palmrest — there is no NTP in the field, and a reset clock breaks TLS.

## 2. Install Hallspeak and lock down the host

Boot into Xubuntu, connect to the internet, and run both setup scripts:

```sh
sudo apt update && sudo apt install -y git
git clone https://github.com/gtsop/event-translation-kit.git ~/event-translation-kit

cd ~/event-translation-kit/scripts
sudo ./install.sh
sudo ./harden.sh
```

`install.sh` installs Docker, `/opt/hallspeak`, systemd units, LightDM auto-login, and pulls `ghcr.io/simon-vajda/hallspeak` and `caddy:2`.

`harden.sh` installs `ufw`, `qrencode`, `zenity`, and `lm-sensors`, then applies the field configuration (if using wired Ethernet for internet, it switches to `10.10.10.10/24` at the end):

- **`/opt/hallspeak/.env` & `Caddyfile`**: pins `PUBLIC_ADDRESS=10.10.10.10` (`HALLSPEAK_STATIC_CONFIG=1`), binds Hallspeak (`:3000`) to `127.0.0.1`, sets `MEDIA_MAX_WORKERS=1` with empty `MEDIA_STUN_URL=`, and serves `:443` (HTTPS) + `:80` (HTTP).
- **Desktop launchers**: **Hallspeak Admin** (`https://10.10.10.10/admin`) and **Guest QR Code** (`http://10.10.10.10/events/<PIN>` PNG generator).
- **Power & logs**: masks sleep/suspend/hibernate targets, sets `HandleLidSwitch=ignore` in `logind` + XFCE Power Manager (with screen-lock disabled), and caps persistent `journald` at `200M`.
- **Firewall & services**: enables `ufw` allowing only `80/tcp`, `443/tcp`, and `44400-44401/tcp+udp`; disables Bluetooth, SSH, CUPS, Avahi, and `apt` timers; pins wired Ethernet to static `10.10.10.10/24` (`HALLSPEAK_DISABLE_WIFI=1` also locks down Wi‑Fi).

## 3. Desktop power, audio, and thermals

1. **Display sleep** (optional, if keeping the screen awake as a booth monitor): **Applications → Settings → Power Manager → Display** → turn **Display power management** off.
2. **Default audio device**: plug in the kit's **USB headset**, open **PulseAudio Volume Control** (or XFCE Sound Settings), and set it as default input and output. Do not use the X201's internal mic, which sits directly over the CPU fan.
3. **Thermals**: run `sensors`. If idle CPU temperature exceeds ~60 °C, clear dust from the left heatsink or repaste before deploying.
4. Shut the X201 down.
