# Event translation kit

Offline Hallspeak field kit built from four roles: **laptop**, **router**, **WAP**, and **switch**.

## Supported hardware

| Role | Supported model | Driver class | Setup guide |
|------|-----------------|--------------|-------------|
| **Laptop** | Lenovo ThinkPad X201 | `hardware.laptop.x201` (`X201LaptopDriver`) | [`docs/setup/01-laptop.md`](docs/setup/01-laptop.md) |
| **Router** | GL.iNet GL-AR750 | `hardware.router.ar750` (`Ar750RouterDriver`) | [`docs/setup/02-router.md`](docs/setup/02-router.md) |
| **WAP** | TP-Link TL-WA1201 | `hardware.wap.wa1201` (`Wa1201WapDriver`) | [`docs/setup/03-wap.md`](docs/setup/03-wap.md) |
| **Switch** | Netgear GS305v3 | `hardware.switch.gs305v3` (`Gs305v3SwitchDriver`) | [`docs/setup/04-switch-and-labels.md`](docs/setup/04-switch-and-labels.md) |

## Architecture

- **`hallspeak_kit/`**: Python 3 core package (zero external runtime pip dependencies; runs out of the box on Xubuntu 24.04 LTS system `python3`) providing the curses setup/status TUI, live compliance checks, laptop provisioning/hardening, and runtime helpers.
- **`hardware/`**: Object-oriented hardware abstraction (`LaptopDriver`, `RouterDriver`, `WapDriver`, `SwitchDriver` in `hardware/base.py`) with automatic driver discovery (`hardware/registry.py`). Adding new hardware only requires implementing the matching subclass at `hardware/<category>/<id>/driver.py` (with optional co-located `ops.sh` helpers for low-level SSH/UCI/OS work).
- **`scripts/`**: Executable Python 3 CLI entrypoints (`kit.py`, `install.py`, `harden.py`, `configure-router.py`, `configure-wap.py`, `configure-switch.py`, etc.) and systemd/Caddy/Compose templates in `scripts/config/`.

## Documentation & tests (Python 3)

**Published docs:** https://gtsop.github.io/event-translation-kit/

```sh
python3 -m pip install -e ".[dev]"
mkdocs serve            # local live preview
mkdocs build --strict   # static site -> site/
pytest                  # run unit & mock hardware tests
```

GitHub Actions deploys `docs/` to GitHub Pages via MkDocs on push to `master`/`main`.

---

## Local Hallspeak test (Docker Compose)

Runs the published Docker image (`server-v0.16.1`) locally for testing outside a kit laptop:

```sh
docker compose up -d
docker compose down
```

1. Open **https://localhost** and accept Caddy's local certificate warning.
2. Complete the admin setup wizard.
3. Create an event + channel, then test speaker studio and listener playback.

Audio uses ports **44400–44403** (UDP+TCP) announced as `PUBLIC_ADDRESS` in `.env`. Open firewall ports `80/tcp`, `443/tcp`, and `44400-44403/tcp+udp` if testing from a phone on the same LAN.
