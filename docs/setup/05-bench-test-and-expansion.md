# Step 5: Bench Test & Expansion

Assemble the kit on the bench, create the Hallspeak admin account (so operators go straight to login), and verify playback on a real phone.

## 1. Assemble and boot

1. Connect to the **switch**:
   - **Port 1 (`1: ROUTER`)** ↔ Router LAN port (`WAN` empty)
   - **Port 2 (`2: LAPTOP`)** ↔ Laptop Ethernet port
   - **Port 3 (`3: WAP`)** ↔ WAP Ethernet port
2. Plug the **USB headset** into the laptop.
3. Switch on the power strip, boot the laptop, and run `sudo /opt/hallspeak/scripts/kit.py` to verify all four hardware roles show `[READY]` (and press `[w]` inside `kit.py` to lock down laptop Wi‑Fi once setup downloads are finished).

## 2. Create the admin account

1. Once Firefox opens **`https://10.10.10.10/admin`** (or launch **Hallspeak Admin** from the Desktop), click **Advanced → Accept the Risk and Continue**. Firefox saves the exception permanently.
2. Complete the administrator setup wizard and record the credentials on the operator card.
3. Create a test Event, add one Channel (e.g. `English`), and toggle both **Enabled**.
4. Launch **Guest QR Code** from the Desktop, enter the 6-digit Event PIN, and verify `Guest-QR-<PIN>.png` opens.

## 3. Phone test (leave cellular data on)

Testing with cellular data active reproduces how guest phones route traffic on an internetless Wi‑Fi network.

1. Join **`Hallspeak-Audio`** on a smartphone. When iOS/Android warns *"No internet connection, Keep Wi‑Fi?"*, choose **Keep / Stay connected / Use network as is** (if you skip that prompt while Mobile Data is on, Android routes `10.10.10.10` over 4G/5G and fails with `ERR_CONNECTION_ABORTED`).
2. Scan `Guest-QR-<PIN>.png` (`http://10.10.10.10/events/<PIN>`, plain `http://` rather than `https://` from the Admin bar) in full Chrome or Safari and confirm the page loads without TLS warnings.
   - *If `https://10.10.10.10` aborts TLS (`ERR_CONNECTION_ABORTED`) even with Mobile Data off, run `sudo /opt/hallspeak/scripts/harden.py` on the laptop to recreate `hallspeak-caddy` with the pinned `10.10.10.10` certificate.*
   - *If the page times out (`ERR_CONNECTION_TIMED_OUT`) with **AP Isolation** enabled on your WAP firmware, run `sudo /opt/hallspeak/scripts/configure-wap.py --skip-update --no-isolation` from the laptop and retest.*
3. On the laptop, open **Speaker Studio** for `English`, select the **USB headset**, and click **Go live**.
4. Tap **Play** on the phone and verify clean audio and `1` active listener in the studio for 30 seconds.
5. Close the laptop lid for 10 seconds while speaking and confirm audio continues uninterrupted.
6. Stop the stream, remove the test event (or pre-create the real event/channels), and shut down the laptop.

## 4. Print for the kit case

- **[Quick card](../operation/quick-card.md)**: operator checklist with Wi‑Fi password and Hallspeak login filled in.
- **Audience Wi‑Fi signs**: `Hallspeak-Audio` SSID + password (or Wi‑Fi join QR) and a note: *"If prompted 'No internet, keep Wi‑Fi connection?', tap Keep."*

---

## Appendix: Adding a 2nd WAP for 100–120 listeners (Port 5)

One WAP comfortably serves ~50–60 listeners. A single laptop CPU core handles 200+ audio streams, so scaling up only requires a second WAP on **Switch Port 5**:

1. Configure WAP 2 headlessly as in [Step 3](03-wap.md) on static IP `10.10.10.3`, non-overlapping 5 GHz channel `44` (`40 MHz` width, leaving WAP 1 on `36+40` and WAP 2 on `44+48`), identical SSID/PSK for automatic client roaming, and **Medium** (`middle`) transmit power on both WAPs placed on opposite sides of the seating area:
   ```sh
   cd /opt/hallspeak/scripts
   # Plug WAP 1 into the laptop (or keep it on Switch Port 3) to lower TX power to middle:
   sudo ./configure-wap.py --skip-update --txpower middle
   # Plug factory-fresh WAP 2 directly into the laptop to provision it at 10.10.10.3 on channel 44:
   sudo ./configure-wap.py --ip 10.10.10.3 --channel 44 --txpower middle
   ```
2. Keep `MEDIA_MAX_WORKERS=1` on a single-event kit (one Event uses a single mediasoup worker regardless of listener count; only raise to `2` if running two simultaneous Events in separate rooms).
