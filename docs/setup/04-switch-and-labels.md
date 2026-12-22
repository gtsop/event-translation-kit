# Step 4: Switch, Cables & Labels

## Supported hardware

- **Netgear GS305v3** (`hardware/switch/gs305v3`)

An unmanaged Gigabit switch requires no software configuration (run `./configure-switch.sh` to print the port map from the CLI). Label all ports, cables, and power adapters clearly so an event operator can assemble the kit without guesswork.

## 1. Switch and device labels

Place a label strip above ports 1–5 on the **switch**:

| Port | Switch label | Connects to |
|------|--------------|-------------|
| **1** | `1: ROUTER` | Router LAN port (`LAN1` on GL-AR750) |
| **2** | `2: LAPTOP` | Laptop Ethernet port |
| **3** | `3: WAP` | WAP Ethernet port (or PoE injector `LAN`) |
| **4** | `4: BOOTH (OPT)` | Optional wired interpreter laptop |
| **5** | `5: WAP 2 (OPT)` | Optional 2nd WAP (`10.10.10.3`) |

Label each device chassis with its role and IP (`LAPTOP 10.10.10.10`, `ROUTER 10.10.10.1`, `WAP 10.10.10.2`, `SWITCH`). Tape over unused ports on the router (such as `WAN` and `LAN2` on the GL-AR750) so only the single LAN port is exposed. If packing a passive PoE injector with the WAP, label its **`WAP`** and **`Switch Port 3 (LAN)`** ports.

## 2. Ethernet cables

Flag both ends of the 3 cables:

- **Cable 1** (~0.5–1 m): `Port 1 ↔ Router LAN`
- **Cable 2** (~1–2 m): `Port 2 ↔ Laptop`
- **Cable 3** (5–15 m): `Port 3 ↔ WAP` *(long enough to mount the WAP elevated with line-of-sight to the audience)*

## 3. Power adapters

Different kit devices can share identical DC barrel plugs at incompatible voltages (for example, the TL-WA1201 uses **12V** while the Netgear GS305v3 uses **5V**; plugging 12V into a 5V switch will damage it). Label both ends of every power cord and color-code matching plugs and jacks with tape:

| Role | Supported model power spec | Cord & chassis label |
|------|----------------------------|----------------------|
| **Switch** | 5V DC barrel (Netgear GS305v3) | `SWITCH ONLY (5V)` |
| **WAP** | 12V DC barrel (TP-Link TL-WA1201) | `WAP ONLY (12V)` |
| **Router** | 5V / 2A Micro-USB (GL.iNet GL-AR750) | `ROUTER` |
| **Laptop** | 20V barrel (Lenovo ThinkPad X201) | `LAPTOP` |

Include a **4-outlet power strip** in the case so the kit runs off a single wall socket.
