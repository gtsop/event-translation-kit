# Hardware Setup — Overview

This section walks through taking each device out of the box **individually**, configuring it on your workbench, and then plugging everything together for a final check before handing the kit to an event operator.

Do the devices in the numbered order below — Step 1 needs normal internet access to download packages and Docker images before locking the ThinkPad onto the offline `10.10.10.0/24` event network.

1. **[01-x201-server.md](01-x201-server.md)** — Pick up the ThinkPad X201 (while connected to home/office internet)
2. **[02-ar750-router.md](02-ar750-router.md)** — Pick up the GL.iNet GL-AR750 by itself
3. **[03-wa1201-wifi-ap.md](03-wa1201-wifi-ap.md)** — Pick up the TP-Link TL-WA1201 by itself
4. **[04-gs305-switch-and-labels.md](04-gs305-switch-and-labels.md)** — Pick up the Netgear GS305v3, cables, and power bricks
5. **[05-bench-test-and-expansion.md](05-bench-test-and-expansion.md)** — Connect all four on your desk, create the admin account, and test a phone

---

## Target architecture (when assembled)

```
                    [ listener phones ]
                            │ 5 GHz Wi‑Fi (40 MHz)
                            ▼
                     ┌──────────────┐
                     │  TL-WA1201   │  AP mode · static 10.10.10.2
                     └──────┬───────┘
                            │ Port 3
  ThinkPad X201 ────────────┤ Port 2
  static 10.10.10.10        │
                            ├── Netgear GS305v3 (Gigabit) ── Port 1 ── GL-AR750 LAN1 (10.10.10.1)
  Wired booth (optional) ───┤ Port 4                                   Wi‑Fi off · WAN empty
  2nd AP (optional) ────────┘ Port 5
```

Why everything plugs into the **Netgear GS305v3**: the GL-AR750 (Creta) only has 10/100 Mbps Ethernet ports, whereas the X201, WA1201, and GS305v3 are Gigabit. Putting the switch in the middle keeps all WebRTC audio and HTTPS traffic on the Gigabit switch backplane; the AR750 only answers DHCP leases and DNS lookups, and ports 4–5 remain open for expansion.

### IP and port table

| Item | Value | Notes |
|------|-------|-------|
| Subnet | `10.10.10.0/24` | Avoids clashes with `192.168.0.x` / `192.168.1.x` |
| GL-AR750 | `10.10.10.1` | Gateway, DHCP (`10.10.10.50`–`250`, `2h` lease), `dnsmasq` |
| TL-WA1201 | `10.10.10.2` | Static IP on the AP |
| Optional 2nd AP | `10.10.10.3` | Static IP on the 2nd AP |
| ThinkPad X201 | `10.10.10.10` | Static IP on Ethernet (no boot-order wait on DHCP) |
| Local DNS name | `hallspeak.lan` → `10.10.10.10` | Unicast DNS on AR750 (do not use `.local`, which OSes reserve for mDNS) |
| X201 open ports | `80/tcp`, `443/tcp`, `44400-44401/tcp+udp` | Port `3000` is bound to `127.0.0.1` only; SSH is off |

---

## Choosing how guest phones handle HTTPS warnings

Hallspeak requires HTTPS (`:443`) for **admin sign-in** (`__Host-` cookie) and **speaker microphone access** (`getUserMedia`). However, if 60 guests scan a self-signed `https://10.10.10.10` QR code, every single phone shows a full-screen *"Connection is not private"* security warning.

Pick one of these two approaches during setup:

- **Default in these scripts (zero domain / zero ongoing renewal):** Caddy serves `https://10.10.10.10` (`:443`) for the admin and interpreter, **and** proxies plain `http://10.10.10.10` (`:80`) straight to Hallspeak without redirecting to HTTPS. Because Hallspeak's listener page only receives audio, **listeners work over plain HTTP with zero browser warnings**. Step 1 places a **"Guest QR Code"** icon on the X201 Desktop that asks for the Event PIN and creates a clean `http://10.10.10.10/events/<PIN>` QR image in one click. *(Minor trade-off: browsers disable automatic screen wake-lock over HTTP, so phone screens dim normally while audio continues playing.)*
- **Optional upgrade (real Let's Encrypt certificate via DNS-01):** If you control a domain or free DuckDNS subdomain (e.g. `hall.example.com`), issue a Let's Encrypt cert at home using DNS-01 (valid 90 days), place `fullchain.pem` and `privkey.pem` in `/opt/hallspeak/certs/` on the X201, reference them in `/opt/hallspeak/Caddyfile`, and map `hall.example.com` → `10.10.10.10` on the AR750. Phones validate Let's Encrypt certs offline against their built-in root store (as long as the X201 clock is accurate), so Hallspeak's built-in `https://` QR code works with zero warnings and keeps phone screens awake.
