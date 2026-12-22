# Event translation kit

Offline Hallspeak field kit built from four roles: **laptop**, **router**, **WAP**, and **switch**.

## Supported hardware

| Role | Supported model | Driver |
|------|-----------------|--------|
| **Laptop** | Lenovo ThinkPad X201 | `hardware/laptop/x201` |
| **Router** | GL.iNet GL-AR750 | `hardware/router/ar750` |
| **WAP** | TP-Link TL-WA1201 | `hardware/wap/wa1201` |
| **Switch** | Netgear GS305v3 | `hardware/switch/gs305v3` |

**Docs:** https://gtsop.github.io/event-translation-kit/

```sh
npm install
npm run docs:dev    # local preview
npm run docs:build  # static site -> docs/.vitepress/dist
```

GitHub Actions deploys `docs/` to GitHub Pages on push to `master`/`main`.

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
