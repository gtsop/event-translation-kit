# Step 5 — Bench test, admin account creation, and expansion notes

Now connect all four pieces on your desk exactly the way an operator will in a hall, create the Hallspeak admin account once, and verify live audio on a real phone before packing the box.

## 1. Connect and power on

1. Plug into the **Netgear GS305v3**:
   - **Port 1** → GL-AR750 `LAN1` (`WAN` empty)
   - **Port 2** → ThinkPad X201 Ethernet
   - **Port 3** → TP-Link TL-WA1201
2. Plug the **USB headset** into the ThinkPad X201.
3. Turn on the power strip (all 4 devices), then press the power button on the X201.

## 2. Create the Hallspeak admin account (one-time)

Doing this now means the event operator never sees the first-run setup wizard — they just sign in with the credentials you give them.

1. Wait for the X201 desktop to load and Firefox to open **`https://10.10.10.10/`** (or double-click **Hallspeak Admin** on the Desktop).
2. Click **Advanced → Accept the Risk and Continue** once in Firefox (Firefox remembers this exception permanently on the X201).
3. Complete the **Create administrator account** wizard. Write down the username and password on the operator sheet inside the kit box.
4. Create a test Event (e.g. `Test Event`), add one Channel (`English`), and toggle **both** the Event and the Channel **Enabled**.
5. Double-click **Guest QR Code** on the X201 Desktop, enter the 6-digit Event PIN shown in Hallspeak, and confirm `Guest-QR-<PIN>.png` opens on screen.

## 3. Real-phone test (keep Mobile Data ON!)

1. Take a smartphone **with cellular / Mobile Data left ON** (this verifies how guest phones behave when joining an offline Wi‑Fi network).
2. Join the **`Hallspeak-Audio`** Wi‑Fi network.
   - When iOS/Android prompts *"This network has no internet access — Keep Wi‑Fi connection?"*, tap **Keep / Always Connect**.
3. Point the phone's camera at the `Guest-QR-<PIN>.png` on the X201 screen and tap the link (`http://10.10.10.10/events/<PIN>`).
   - Confirm it opens **with zero certificate warnings**.
   - *(If the page fails to load while **AP Isolation** is enabled on your WA1201 firmware revision, open `http://10.10.10.2` from the X201, turn AP Isolation off on the WA1201, and re-test.)*
4. On the X201, open the **Speaker Studio** for `English`, choose the **USB headset** microphone, and click **Go live**.
5. On the phone, select `English` and tap **Play**:
   - Confirm clear headset speech in your phone earbuds, `1` listener shown on the X201 studio screen, and stable playback for at least 30 seconds.
   - Close the X201 laptop lid for 10 seconds while speaking into the headset — confirm audio **keeps playing** without the laptop sleeping.
6. End the broadcast, delete or disable the `Test Event` (or create the real Event/Channels in advance for your operator!), and shut down the X201 cleanly (`Applications → Log Out → Shut Down`).

## 4. Print and pack into the kit box

Print two sheets and put them in the box:
1. **[Quick card](/operation/quick-card)** — 1-page setup card for the operator (fill in the Wi‑Fi password and Hallspeak admin login).
2. **Audience Wi‑Fi posters** showing:
   - Wi‑Fi Name: `Hallspeak-Audio` + Password (plus a standard Wi‑Fi QR code if you want one-scan Wi‑Fi join)
   - Note: *"If your phone asks 'No internet — keep Wi‑Fi connection?', tap Keep (or turn off Mobile Data while listening)."*

---

## Appendix: Expanding to 100–120 listeners with a second AP (Port 5)

One TL-WA1201 handles ~50–60 simultaneous listeners well. Because the X201 CPU can easily handle 200+ audio streams on a single core, scaling up for a larger hall only requires plugging a **second access point** into **GS305v3 Port 5**:

1. Configure the second WA1201 identically to [Step 3](03-wa1201-wifi-ap.md), **except**:
   - **Static IP**: `10.10.10.3`
   - **5 GHz Channel**: **`44`** at **`40 MHz`** width (while AP 1 stays on channel **`36`** at **`40 MHz`** — this gives two completely non-overlapping 40 MHz channels: `36+40` and `44+48`)
   - **SSID & Password**: **exact same** `Hallspeak-Audio` SSID and WPA2 password as AP 1 so phones roam seamlessly
   - **Transmit Power**: drop **both** AP 1 and AP 2 from High to **Medium**, and place them at opposite sides/halves of the seating area
2. Leave `MEDIA_MAX_WORKERS=1` on the X201 unchanged (one Event always uses one worker regardless of listener count; only raise `MEDIA_MAX_WORKERS` to `2` if running two completely separate Events in two rooms on the same network).
