# Kit Orchestration Scripts

Run **`sudo ./kit.py`** as the single interactive TUI to select your hardware models, inspect live setup/compliance checks across all four roles (`laptop`, `router`, `wap`, `switch`), and automatically provision or fix anything out of state.

Core orchestration lives in [`../hallspeak_kit/`](../hallspeak_kit/), shared config templates live in [`config/`](config/), and hardware driver classes live in [`../hardware/`](../hardware/) (`hardware/<category>/<id>/driver.py`). All runtime scripts use only the Python 3 standard library (plus preinstalled Xubuntu system tools), so no `pip install` is required on the field laptop.

## Hardware driver interface (`hardware/base.py`)

Each device role defines an abstract Python base class discovered automatically by `HardwareRegistry`:

| Category | Base class | Concrete driver | Path |
|----------|------------|-----------------|------|
| `laptop` | `LaptopDriver` | `X201LaptopDriver` (Lenovo ThinkPad X201) | `../hardware/laptop/x201/driver.py` (+ `ops.sh`) |
| `router` | `RouterDriver` | `Ar750RouterDriver` (GL.iNet GL-AR750) | `../hardware/router/ar750/driver.py` (+ `ops.sh`) |
| `wap` | `WapDriver` | `Wa1201WapDriver` (TP-Link TL-WA1201) | `../hardware/wap/wa1201/driver.py` (+ `wa1201_api.py`) |
| `switch` | `SwitchDriver` | `Gs305v3SwitchDriver` (Netgear GS305v3) | `../hardware/switch/gs305v3/driver.py` |

To add support for new hardware, create `hardware/<category>/<driver_id>/driver.py` subclassing `LaptopDriver`, `RouterDriver`, `WapDriver`, or `SwitchDriver`. Driver methods can be written in pure Python or invoke a co-located shell script via `self.run_bash_helper("ops.sh", [...])` for SSH/OpenWrt/OS commands.

Full documentation: **https://gtsop.github.io/event-translation-kit/**

## Primary entrypoint

| Script | Usage | Purpose |
|--------|-------|---------|
| `kit.py` | `sudo ./kit.py` | Interactive TUI dashboard: checks live state of laptop, router, WAP, and switch, and prompts to fix anything out of spec |
| `kit.py` | `sudo ./kit.py --check` | Non-interactive color status report (exits `0` if all roles ready, `1` if any role needs fix) |
| `kit.py` | `sudo ./kit.py --json` | Machine-readable JSON status output |

## Underlying stage & helper scripts (invoked by `kit.py`)

| Script | Usage | Purpose |
|--------|-------|---------|
| `install.py` | `sudo ./install.py [--reselect]` | Install Docker, XFCE auto-login, `/opt/hallspeak`, pull images, and run `LaptopDriver.install_hook()` |
| `harden.py` | `sudo ./harden.py [--reselect]` | Converge field-kit config (`10.10.10.10`, Caddy, UFW, power, shortcuts, `LaptopDriver.harden_hook()`) |
| `configure-router.py` | `sudo ./configure-router.py [--reset] [--skip-update]` | Configure the selected router headlessly via `RouterDriver.configure()` |
| `configure-wap.py` | `sudo ./configure-wap.py [--reset] [--skip-update]` | Configure the selected WAP headlessly via `WapDriver.configure()` |
| `configure-switch.py` | `./configure-switch.py [--interactive]` | Print port/power labeling and record label verification via `SwitchDriver.configure()` |
| `setup-lan-ip.py` | `sudo ./setup-lan-ip.py router\|wap\|reset` | Add/remove temporary Ethernet IPs for factory router or WAP subnets |
| `enable-wifi-debug.py` | `sudo ./enable-wifi-debug.py [on\|--off\|status]` | Toggle laptop Wi-Fi on for debugging or off for event lockdown |
| `debug-crash.py` | `sudo ./debug-crash.py [--setup-only]` | Enable persistent journald & dump crash/panic diagnostics via `LaptopDriver.collect_diagnostics()` |
| `wipe-event-data.py` | `sudo ./wipe-event-data.py` | Wipe Hallspeak SQLite DB and admin credentials (keeps Docker images) |
| `open-admin.py` | *(Desktop launcher)* | Open `https://10.10.10.10/admin` in Firefox |
| `guest-qr.py` | *(Desktop launcher)* | Generate `http://10.10.10.10/events/<PIN>` guest QR PNG |
| `start-hallspeak.py` | *(systemd unit)* | Boot entrypoint for `hallspeak.service` |
