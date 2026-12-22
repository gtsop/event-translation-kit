# X201 Scripts

All setup, repair, and debugging scripts live here (`scripts/`). Templates and systemd/desktop files used by the installers live in [`config/`](config/).

Full documentation: **https://gtsop.github.io/event-translation-kit/**

## Scripts

| Script | Usage | Purpose |
|--------|-------|---------|
| `install.sh` | `sudo ./install.sh` | Install Docker, XFCE auto-login, `/opt/hallspeak`, and pull images |
| `harden.sh` | `sudo ./harden.sh` | Converge field-kit config (`10.10.10.10`, Caddy, UFW, power, shortcuts) |
| `configure-ar750.sh` | `sudo ./configure-ar750.sh [--reset] [--skip-update]` | Full headless AR750 setup: optional reset + first-boot init + firmware update + OpenWrt `uci` config |
| `setup-lan-ip.sh` | `sudo ./setup-lan-ip.sh ar750\|wa1201\|reset` | Add/remove temporary Ethernet IPs to reach factory router/AP UIs |
| `enable-wifi-debug.sh` | `sudo ./enable-wifi-debug.sh [on\|--off\|status]` | Toggle Wi‑Fi on for debugging or off for event lockdown |
| `debug-crash.sh` | `sudo ./debug-crash.sh [--setup-only]` | Enable persistent journald & dump crash/panic diagnostics |
| `wipe-event-data.sh` | `sudo ./wipe-event-data.sh` | Wipe Hallspeak SQLite DB and admin credentials (keeps Docker images) |
| `open-admin.sh` | *(Desktop launcher)* | Open `https://10.10.10.10/admin` in Firefox |
| `guest-qr.sh` | *(Desktop launcher)* | Generate `http://10.10.10.10/events/<PIN>` guest QR PNG |
| `start-hallspeak.sh` | *(systemd unit)* | Boot entrypoint for `hallspeak.service` |
| `detect-public-address.sh` | *(internal)* | Dynamic IPv4 helper prior to `harden.sh` |
