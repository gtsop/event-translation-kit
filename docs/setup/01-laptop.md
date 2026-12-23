# Step 1: Laptop

## Supported hardware

- **Lenovo ThinkPad X201** (`hardware/laptop/x201`)

Connect the laptop to normal internet (Ethernet or Wi‑Fi) for initial OS package and Docker image downloads.

## 1. Install Xubuntu 24.04 LTS

1. Download Xubuntu 24.04 LTS 64-bit Desktop ([downloads page](https://xubuntu.org/download/) · [direct ISO](https://ubuntu.ipacct.com/xubuntu/24.04/release/xubuntu-24.04.5-desktop-amd64.iso)) and [SHA256SUMS](https://ubuntu.ipacct.com/xubuntu/24.04/release/SHA256SUMS), then verify and write to an installer USB drive (`/dev/sdX`):
   ```sh
   sha256sum -c SHA256SUMS --ignore-missing
   sudo dd if=xubuntu-24.04.5-desktop-amd64.iso of=/dev/sdX bs=4M status=progress oflag=sync
   ```
2. Boot the laptop from the installer, choose the **Desktop** install onto the **internal SSD**, create one user account (e.g. `operator`), and remove the installer drive when prompted at reboot.
3. Enter BIOS on reboot and check the system date/time. If the laptop loses time when unplugged from AC power, replace its CMOS battery. There is no NTP in the field, and a reset clock breaks TLS.
   - *ThinkPad X201 note*: boot menu is `F12`, BIOS setup is `F1`, and the **CR2032** CMOS battery sits under the palmrest.

## 2. Launch the interactive setup & check TUI

Boot into Xubuntu, connect to the internet, clone the repository, and run `kit.py`:

```sh
sudo apt update && sudo apt install -y git
git clone https://github.com/gtsop/event-translation-kit.git ~/event-translation-kit

cd ~/event-translation-kit/scripts
sudo ./kit.py
```

On first launch, `kit.py` prompts you to select the **laptop**, **router**, **WAP**, and **switch** models in your kit (saving `/opt/hallspeak/hardware.conf`), scans all checks across all four roles, and prompts to fix out-of-spec items automatically. Fixing the **Laptop** runs `install.py` and `harden.py` using the matching `LaptopDriver` class (`hardware/laptop/<id>/driver.py`):

- **`install.py`**: installs Docker, `/opt/hallspeak` (including `hallspeak_kit/`, `hardware/`, and `scripts/`), systemd units, LightDM auto-login, and pulls `ghcr.io/simon-vajda/hallspeak` and `caddy:2`.
- **`harden.py`**: installs `ufw`, `qrencode`, `zenity`, and driver packages, then converges the field configuration (if using wired Ethernet for internet, it switches to `10.10.10.10/24` at the end):
  - **`/opt/hallspeak/.env` & `Caddyfile`**: pins `PUBLIC_ADDRESS=10.10.10.10` (`HALLSPEAK_STATIC_CONFIG=1`), binds Hallspeak (`:3000`) to `127.0.0.1`, sets `MEDIA_MAX_WORKERS` from the laptop driver (`1` on `x201`) with empty `MEDIA_STUN_URL=`, and serves `:443` (HTTPS) + `:80` (HTTP).
  - **Desktop launchers**: **Hallspeak Admin** (`https://10.10.10.10/admin`) and **Guest QR Code** (`http://10.10.10.10/events/<PIN>` PNG generator).
  - **Power & logs**: masks sleep/suspend/hibernate targets, disables lid-close suspend and screen lock (`logind` + XFCE Power Manager), and caps persistent `journald` at `200M`.
  - **Firewall & services**: enables `ufw` allowing only `80/tcp`, `443/tcp`, and `44400-44401/tcp+udp`; disables Bluetooth, SSH, CUPS, Avahi, and `apt` timers; pins wired Ethernet to static `10.10.10.10/24` (`[w]` in `kit.py` toggles laptop Wi‑Fi lockdown).

*(For non-interactive status checks, run `sudo ./kit.py --check`; to run laptop stages directly, use `sudo ./install.py` and `sudo ./harden.py`.)*

## 3. Desktop power, audio, and thermals

1. **Display sleep** (optional, if keeping the screen awake as a booth monitor): **Applications → Settings → Power Manager → Display** → turn **Display power management** off.
2. **Default audio device**: plug in the kit's **USB headset**, open **PulseAudio Volume Control** (or XFCE Sound Settings), and set it as default input and output. Do not use the laptop's internal mic, which picks up fan and chassis noise.
3. **Thermals**: run `sensors`. If idle CPU temperature exceeds ~60 °C, clear dust from the heatsink or repaste before deploying.
4. Leave the laptop on if continuing straight to [Step 2 (Router)](02-router.md), or shut it down.
