# Step 5: Bench Test & Expansion

## Supported hardware

| Role | Supported model |
|------|-----------------|
| **Laptop** | Lenovo ThinkPad X201 |
| **Router** | GL.iNet GL-AR750 |
| **WAP** | TP-Link TL-WA1201 |
| **Switch** | Netgear GS305v3 |

Assemble the kit on the bench, create the Hallspeak admin account (so operators go straight to login), and verify playback on a real phone.

## 1. Assemble and boot

1. Connect to the **switch**:
   - **Port 1 (`1: ROUTER`)** ↔ Router LAN port (`WAN` empty)
   - **Port 2 (`2: LAPTOP`)** ↔ Laptop Ethernet port
   - **Port 3 (`3: WAP`)** ↔ WAP Ethernet port
2. Plug the **USB headset** into the laptop.
3. Switch on the power strip, boot the laptop, and run `sudo /opt/hallspeak/scripts/kit.sh` to verify all four hardware roles show `[READY]` (and press `[w]` inside `kit.sh` to lock down laptop Wi‑Fi once setup downloads are finished).

## 2. Create the admin account

1. Once Firefox opens **`https://10.10.10.10/admin`** (or launch **Hallspeak Admin** from the Desktop), click **Advanced → Accept the Risk and Continue**. Firefox saves the exception permanently.
2. Complete the administrator setup wizard and record the credentials on the operator card.
3. Create a test Event, add one Channel (e.g. `English`), and toggle both **Enabled**.
4. Launch **Guest QR Code** from the Desktop, enter the 6-digit Event PIN, and verify `Guest-QR-<PIN>.png` opens.

## 3. Phone test (leave cellular data on)

Testing with cellular data active reproduces how guest phones route traffic on an internetless Wi‑Fi network.

1. Join **`Hallspeak-Audio`** on a smartphone. When iOS/Android warns *"No internet connection, Keep Wi‑Fi?"*, choose **Keep / Always Connect**.
2. Scan `Guest-QR-<PIN>.png` (`http://10.10.10.10/events/<PIN>`) and confirm the page loads without TLS warnings.
   - *If the page times out with **AP Isolation** enabled on your WAP firmware, open `http://10.10.10.2` from the laptop, disable AP Isolation, and retest.*
3. On the laptop, open **Speaker Studio** for `English`, select the **USB headset**, and click **Go live**.
4. Tap **Play** on the phone and verify clean audio and `1` active listener in the studio for 30 seconds.
5. Close the laptop lid for 10 seconds while speaking and confirm audio continues uninterrupted.
6. Stop the stream, remove the test event (or pre-create the real event/channels), and shut down the laptop.

## 4. Print for the kit case

- **[Quick card](/operation/quick-card)**: operator checklist with Wi‑Fi password and Hallspeak login filled in.
- **Audience Wi‑Fi signs**: `Hallspeak-Audio` SSID + password (or Wi‑Fi join QR) and a note: *"If prompted 'No internet, keep Wi‑Fi connection?', tap Keep."*

---

## Appendix: Adding a 2nd WAP for 100–120 listeners (Port 5)

One WAP comfortably serves ~50–60 listeners. A single laptop CPU core handles 200+ audio streams, so scaling up only requires a second WAP on **Switch Port 5**:

1. Configure WAP 2 as in [Step 3](03-wap.md) with these differences:
   - **Static IP**: `10.10.10.3`
   - **5 GHz Channel**: **`44`** @ **`40 MHz`** (WAP 1 stays on **`36`** @ **`40 MHz`**, giving non-overlapping `36+40` and `44+48` blocks)
   - **SSID & PSK**: identical to WAP 1 so clients roam automatically
   - **Transmit Power**: set **both** WAPs to **Medium** and place them on opposite sides of the seating area
2. Keep `MEDIA_MAX_WORKERS=1` on a single-event kit (one Event uses a single mediasoup worker regardless of listener count; only raise to `2` if running two simultaneous Events in separate rooms).
