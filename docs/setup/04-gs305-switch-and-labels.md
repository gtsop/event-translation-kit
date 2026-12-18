# Step 4 — Prepare the Netgear GS305v3, cables, and power adapters

The **Netgear GS305v3** is an unmanaged Gigabit switch — it has no login page, IP address, or software settings. Your only job here is physical labeling so a non-technical operator can plug the kit together in two minutes without guessing ports or mixing up barrel-plug voltages.

## 1. Label the 5 ports on the GS305v3

Put a strip of painter's tape or a label-maker strip across the top edge of the switch above ports 1–5:

| Port | Label to put on switch | What plugs in |
|------|------------------------|---------------|
| **1** | `1: ROUTER` | GL-AR750 `LAN1` port |
| **2** | `2: SERVER` | ThinkPad X201 Ethernet port |
| **3** | `3: WIFI` | TP-Link TL-WA1201 (or `LAN` port of its PoE injector) |
| **4** | `4: BOOTH (OPT)` | Optional separate laptop for an interpreter |
| **5** | `5: EXTRA WIFI` | Optional second access point for larger halls |

Also put a tiny piece of tape **over** the `WAN` and `LAN2` ports on the **GL-AR750** if you want the kit foolproof — that way an operator can physically only plug the router cable into `LAN1`.

## 2. Label both ends of the 3 Ethernet cables

Color-coded cables make setup effortless if you have them; otherwise wrap a tape flag near both plugs of each cable:

- **Cable 1** (short, ~0.5–1 m): `Port 1 ↔ Router LAN1`
- **Cable 2** (medium, ~1–2 m): `Port 2 ↔ ThinkPad X201`
- **Cable 3** (long, **5–15 m** recommended!): `Port 3 ↔ TP-Link Wi‑Fi AP`  
  *(Packing one long Ethernet cable lets the operator place the TP-Link WA1201 up high on a shelf, windowsill, or stand away from the table — the single biggest boost to hall Wi‑Fi quality.)*

## 3. Label every power adapter (important!)

Three devices in this kit use round plugs or USB, at **different voltages**:

| Device | Typical power adapter | Label to put on both ends of the cord |
|--------|-----------------------|---------------------------------------|
| **Netgear GS305v3** | **5V DC** barrel plug | **`SWITCH ONLY (5V)`** |
| **TP-Link TL-WA1201** | **12V DC** barrel plug | **`TP-LINK WIFI ONLY (12V)`** |
| **GL.iNet GL-AR750** | **5V / 2A** Micro-USB | **`ROUTER (Micro-USB)`** |
| **ThinkPad X201** | **20V** Lenovo barrel plug | **`THINKPAD`** |

Plugging the 12V TP-Link adapter into the 5V Netgear switch can permanently damage the switch — color tape (e.g. red tape on both the 12V plug and the WA1201 jack; blue tape on the 5V plug and GS305 jack) prevents accidents in a dim hall.

Pack a **4-outlet power strip** in the box so the operator only needs a single wall socket at the venue.

Move on to [Step 5 — Bench test & expansion](05-bench-test-and-expansion.md).
