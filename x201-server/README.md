# ThinkPad X201 base server installer

Base Hallspeak + Caddy + XFCE desktop installer for a fresh **Xubuntu 24.04 LTS (amd64)** installation on the ThinkPad X201's internal SSD.

Full step-by-step guide: **https://gtsop.github.io/event-translation-kit/setup/01-x201-server**

## Usage

After installing Xubuntu onto the X201 SSD and connecting to the internet once:

```sh
sudo ./install.sh
cd ../kit/setup/files
sudo ./harden.sh
```

## Installed layout on the X201

| Path | Role |
|------|------|
| `/opt/hallspeak/` | Docker Compose stack, `Caddyfile`, `.env`, helper scripts |
| `/opt/hallspeak/data/` | Persistent SQLite database & admin credentials |
| `hallspeak.service` | Starts Hallspeak + Caddy automatically on boot |
| `~/Desktop/` | **Hallspeak Admin** and **Guest QR Code** launchers |

To wipe all events and admin credentials while keeping Docker images cached on the SSD:

```sh
sudo /opt/hallspeak/scripts/wipe-event-data.sh
```
