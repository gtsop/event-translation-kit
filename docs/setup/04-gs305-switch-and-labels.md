# Step 4 — Netgear GS305v3, Cables & Labels

The GS305v3 requires no configuration; label all ports, cables, and power adapters clearly so an event operator can assemble the kit without guesswork.

## 1. Switch and device labels

Place a label strip above ports 1–5 on the **Netgear GS305v3**:

| Port | Switch label | Connects to |
|------|--------------|-------------|
| **1** | `1: ROUTER` | GL-AR750 `LAN1` |
| **2** | `2: SERVER` | ThinkPad X201 Ethernet |
| **3** | `3: WIFI` | TP-Link TL-WA1201 (or PoE injector `LAN`) |
| **4** | `4: BOOTH (OPT)` | Optional wired interpreter laptop |
| **5** | `5: EXTRA WIFI` | Optional 2nd AP (`10.10.10.3`) |

Label each device chassis with its role/IP, and tape over `WAN` and `LAN2` on the **GL-AR750** so only `LAN1` is exposed. If packing the WA1201's passive PoE injector, label its **`AP`** and **`Switch Port 3 (LAN)`** ports.

## 2. Ethernet cables

Flag both ends of the 3 cables:

- **Cable 1** (~0.5–1 m): `Port 1 ↔ Router LAN1`
- **Cable 2** (~1–2 m): `Port 2 ↔ ThinkPad X201`
- **Cable 3** (5–15 m): `Port 3 ↔ TP-Link Wi‑Fi AP` *(long enough to mount the AP elevated with line-of-sight to the audience)*

## 3. Power adapters

The WA1201 (**12V**) and GS305v3 (**5V**) both use DC barrel plugs — plugging 12V into the 5V switch will damage it. Label both ends of every cord and color-code matching barrel plugs and jacks with tape:

| Device | Adapter | Label |
|--------|---------|-------|
| **Netgear GS305v3** | 5V DC barrel | `SWITCH ONLY (5V)` |
| **TP-Link TL-WA1201** | 12V DC barrel | `TP-LINK WIFI ONLY (12V)` |
| **GL.iNet GL-AR750** | 5V / 2A Micro-USB | `ROUTER (Micro-USB)` |
| **ThinkPad X201** | 20V Lenovo barrel | `THINKPAD` |

Include a **4-outlet power strip** in the case so the kit runs off a single wall socket.
