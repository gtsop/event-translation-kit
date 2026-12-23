# Kit Orchestration Scripts

Run **`sudo ./kit.sh`** as the single interactive TUI to select your hardware models, inspect live setup/compliance checks across all four roles (`laptop`, `router`, `wap`, `switch`), and automatically provision or fix anything out of state.

Shared config templates live in [`config/`](config/) and model-specific hardware drivers live in [`../hardware/`](../hardware/) (`hardware/<category>/<model>/`).

## Supported hardware drivers

| Category | Driver ID | Model | Path |
|----------|-----------|-------|------|
| `laptop` | `x201` | Lenovo ThinkPad X201 | `../hardware/laptop/x201` |
| `router` | `ar750` | GL.iNet GL-AR750 | `../hardware/router/ar750` |
| `wap` | `wa1201` | TP-Link TL-WA1201 | `../hardware/wap/wa1201` |
| `switch` | `gs305v3` | Netgear GS305v3 | `../hardware/switch/gs305v3` |

Full documentation: **https://gtsop.github.io/event-translation-kit/**

## Primary entrypoint

| Script | Usage | Purpose |
|--------|-------|---------|
| `kit.sh` | `sudo ./kit.sh` | Interactive TUI dashboard: checks live state of laptop, router, WAP, and switch, and prompts to fix anything out of spec |
| `kit.sh` | `sudo ./kit.sh --check` | Non-interactive color status report (exits `0` if all roles ready, `1` if any role needs fix) |
| `kit.sh` | `sudo ./kit.sh --json` | Machine-readable JSON status output |

## Underlying stage & helper scripts (invoked by `kit.sh`)

| Script | Usage | Purpose |
|--------|-------|---------|
| `install.sh` | `sudo ./install.sh [--reselect]` | Install Docker, XFCE auto-login, `/opt/hallspeak`, pull images, and run laptop driver install hook |
| `harden.sh` | `sudo ./harden.sh [--reselect]` | Converge field-kit config (`10.10.10.10`, Caddy, UFW, power, shortcuts, laptop driver harden hook) |
| `configure-router.sh` | `sudo ./configure-router.sh [--reset] [--skip-update]` | Configure the selected router headlessly via `hardware/router/<id>` |
| `configure-wap.sh` | `sudo ./configure-wap.sh [--interactive\|--done]` | Prepare/clean up temporary subnet and show steps for `hardware/wap/<id>` |
| `configure-switch.sh` | `./configure-switch.sh [--interactive]` | Print port/power labeling and record label verification for `hardware/switch/<id>` |
| `setup-lan-ip.sh` | `sudo ./setup-lan-ip.sh router\|wap\|reset` | Add/remove temporary Ethernet IPs for factory router or WAP subnets |
| `enable-wifi-debug.sh` | `sudo ./enable-wifi-debug.sh [on\|--off\|status]` | Toggle laptop Wi‑Fi on for debugging or off for event lockdown |
| `debug-crash.sh` | `sudo ./debug-crash.sh [--setup-only]` | Enable persistent journald & dump crash/panic diagnostics via laptop driver |
| `wipe-event-data.sh` | `sudo ./wipe-event-data.sh` | Wipe Hallspeak SQLite DB and admin credentials (keeps Docker images) |
| `open-admin.sh` | *(Desktop launcher)* | Open `https://10.10.10.10/admin` in Firefox |
| `guest-qr.sh` | *(Desktop launcher)* | Generate `http://10.10.10.10/events/<PIN>` guest QR PNG |
| `start-hallspeak.sh` | *(systemd unit)* | Boot entrypoint for `hallspeak.service` |
| `detect-public-address.sh` | *(internal)* | Dynamic IPv4 helper prior to `harden.sh` |
