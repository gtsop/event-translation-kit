# Hardware Setup

Configure each device individually on the bench, label everything, then assemble and test before packing the kit. Steps 1 and 2 require temporary internet access (for Ubuntu/Docker pulls and installing LuCI on the router); after that, the kit runs completely offline.

1. **[ThinkPad X201](01-x201-server.md)** — Xubuntu 24.04 LTS, Hallspeak + Caddy stack, host lockdown
2. **[GL.iNet GL-AR750](02-ar750-router.md)** — DHCP (`10.10.10.50–250`) and offline `dnsmasq`
3. **[TP-Link TL-WA1201](03-wa1201-wifi-ap.md)** — 5 GHz-only access point (`10.10.10.2`)
4. **[Netgear GS305v3 & labels](04-gs305-switch-and-labels.md)** — switch ports, cables, and power adapters
5. **[Bench test & expansion](05-bench-test-and-expansion.md)** — admin account setup, live phone test, optional 2nd AP

## Topology

```
                    [ listener phones ]
                            │ 5 GHz Wi‑Fi (40 MHz, ch 36)
                            ▼
                     ┌──────────────┐
                     │  TL-WA1201   │  AP mode · 10.10.10.2
                     └──────┬───────┘
                            │ Port 3
  ThinkPad X201 ────────────┤ Port 2
  10.10.10.10               │
                            ├── Netgear GS305v3 (Gigabit) ── Port 1 ── GL-AR750 LAN1 (10.10.10.1)
  Wired booth (optional) ───┤ Port 4                                   Wi‑Fi off · WAN empty
  2nd AP (optional) ────────┘ Port 5
```

The GL-AR750 only has 10/100 Mbps Ethernet ports, while the X201, WA1201, and GS305v3 are Gigabit. Placing the GS305v3 at the center keeps all WebRTC and HTTP/S traffic on the Gigabit backplane; the AR750 only handles DHCP and DNS.

| Item | Value | Notes |
|------|-------|-------|
| Subnet | `10.10.10.0/24` | |
| GL-AR750 | `10.10.10.1` | Gateway, DHCP `10.10.10.50–250` (`2h` lease), `dnsmasq` |
| TL-WA1201 | `10.10.10.2` | Static IP; optional 2nd AP uses `10.10.10.3` |
| ThinkPad X201 | `10.10.10.10` | Static IP on Ethernet |
| Local DNS | `hallspeak.lan` → `10.10.10.10` | Unicast DNS on AR750 (avoid `.local`, reserved for mDNS) |
| X201 open ports | `80/tcp`, `443/tcp`, `44400-44401/tcp+udp` | App port `3000` bound to `127.0.0.1` only; SSH disabled |

## TLS vs. guest HTTP

Hallspeak requires HTTPS (`:443`) for admin login (`__Host-` cookie) and speaker microphone capture (`getUserMedia`), which produces a browser warning on self-signed certs. To avoid walking 60 guests through certificate warnings:

- **Default (`Caddyfile.kit`):** Caddy serves `https://10.10.10.10` (`:443`) with an internal cert for the admin/interpreter, and reverse-proxies plain `http://10.10.10.10` (`:80`) directly to Hallspeak without redirecting to HTTPS. Listener playback works over HTTP with no warnings; the **Guest QR Code** desktop tool generates `http://10.10.10.10/events/<PIN>` QR codes. *(Trade-off: browsers disable the Screen Wake Lock API over HTTP, so phone screens dim normally while audio keeps playing.)*
- **Optional (Let's Encrypt via DNS-01):** Issue a certificate for a domain you control (e.g. `hall.example.com`) via DNS-01, copy `fullchain.pem` and `privkey.pem` to `/opt/hallspeak/certs/` on the X201, reference them in `/opt/hallspeak/Caddyfile`, and point `hall.example.com` → `10.10.10.10` in `dnsmasq` on the AR750. Phones validate the cert offline against their root store as long as the X201 clock is accurate, and renew every <90 days.
