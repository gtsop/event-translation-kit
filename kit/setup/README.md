# Hardware setup scripts

Published guide: **https://gtsop.github.io/event-translation-kit/setup/**

Scripts and config templates used by Step 1:

| File | Purpose |
|------|---------|
| [`files/harden.sh`](files/harden.sh) | Apply field-kit `.env` / Caddyfile, firewall, power, desktop icons |
| [`files/guest-qr.sh`](files/guest-qr.sh) | Desktop “Guest QR Code” helper |
| [`files/enable-wifi-debug.sh`](files/enable-wifi-debug.sh) | Temporarily re-enable Wi‑Fi for debugging |
| [`files/debug-crash.sh`](files/debug-crash.sh) | After a panic/freeze: persistent journal + previous-boot / pstore report |
| [`files/Caddyfile.kit`](files/Caddyfile.kit) | Caddy HTTPS + plain HTTP guest proxy |
| [`files/env.kit`](files/env.kit) | Hallspeak env for static `10.10.10.10` |
