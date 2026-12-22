# Event translation kit

Offline Hallspeak field kit (ThinkPad X201 + GL-AR750 + TL-WA1201 + GS305v3).

**Docs:** https://gtsop.github.io/event-translation-kit/

```sh
npm install
npm run docs:dev    # local preview
npm run docs:build  # static site → docs/.vitepress/dist
```

GitHub Actions deploys `docs/` to GitHub Pages on push to `master`/`main`.

---

## Hallspeak local test

Runs the published Docker image (no source clone). Release files from [server-v0.16.1](https://github.com/simon-vajda/hallspeak/releases/tag/server-v0.16.1).

## Start / stop

```sh
docker compose up -d
docker compose down
```

## Use it

1. Open **https://localhost** and accept Caddy’s local certificate warning.
2. Complete the admin setup wizard (first visitor becomes admin).
3. Create an event + channel, then try the speaker studio and listener.

Caddy terminates HTTPS in front of Hallspeak (mic access needs HTTPS). Audio uses ports **44400–44403** (UDP+TCP) announced as `PUBLIC_ADDRESS` in `.env` (currently `192.168.1.193`).

If a phone on the same Wi‑Fi cannot reach the machine, open the firewall for TCP/UDP `443`, `80`, and `44400-44403`. On this host, connecting via the LAN IP was blocked while `localhost` worked.

## Notes

- Change `PUBLIC_ADDRESS` in `.env` if your LAN IP changes, then `docker compose up -d`.
- Guide: https://hallspeak.app/getting-started/installation/
