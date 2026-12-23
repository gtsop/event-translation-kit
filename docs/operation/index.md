# Hallspeak Event Operator Guide

## Supported hardware

| Role | Supported model |
|------|-----------------|
| **Laptop** | Lenovo ThinkPad X201 |
| **Router** | GL.iNet GL-AR750 |
| **WAP (Wi‑Fi Access Point)** | TP-Link TL-WA1201 |
| **Switch** | Netgear GS305v3 |

This kit creates its **own private Wi‑Fi network** for live translation in the hall. It does **not** need venue Wi‑Fi or an internet connection.

Allow **15 minutes** before guests arrive to set everything up and test with one phone.

---

## What is in the box

1. **Laptop** + power adapter *(labeled `LAPTOP`; runs the translation system)*
2. **WAP (Wi‑Fi access point)** + power adapter *(labeled `WAP`; creates the hall Wi‑Fi)*
3. **Switch** + power adapter *(labeled `SWITCH`; 5-port cable hub)*
4. **Router** + power adapter *(labeled `ROUTER`; hands out addresses to phones)*
5. **3 labeled network cables** (1 short, 1 medium, 1 long)
6. **USB headset** *(for the interpreter)*
7. **Power strip** and printed **Wi‑Fi signs**

> **Check the power labels before plugging in!**  
> The WAP (`12V` on TL-WA1201) and the switch (`5V` on GS305v3) can use identical round power plugs at different voltages. Always match the label and color tape on each cord to the label on the device.

---

## Step 1: Place the gear and plug in the network cables

1. **Put the WAP up high** on a shelf, tall stand, or windowsill with a clear view of the seats (not hidden under a table or behind laptops). Run the **long network cable** from it back to your table.
2. Put the **laptop**, the **switch**, and the **router** on your table near the power strip.
3. Plug the **3 network cables** into the numbered ports on the **switch**:
   - **Switch Port 1 (`1: ROUTER`)** ↔ exposed LAN port on the **router** *(leave any taped-over `WAN` port empty)*
   - **Switch Port 2 (`2: LAPTOP`)** ↔ network port on the **laptop**
   - **Switch Port 3 (`3: WAP`)** ↔ **WAP** *(if using a PoE power block on the cable, `LAN` goes to Switch Port 3 and `PoE`/`WAP` goes to the WAP)*
4. Plug the **USB headset** into any USB port on the **laptop**.

*(Optional: if an interpreter brought their own laptop with an Ethernet adapter, plug their laptop into **Switch Port 4**.)*

---

## Step 2: Turn everything on

1. Plug all four power adapters into the power strip (**match each cord label to its device!**) and switch the power strip on.
2. Open the **laptop** and press its **Power** button.
3. After about a minute, the desktop appears and **Firefox** opens the Hallspeak sign-in page automatically.
   - *If Firefox did not open on its own, double-click **Hallspeak Admin** on the Desktop.*
4. **Quick check: glance at the date and time** in the corner of the laptop screen.
   - If the date or year is wrong (because the laptop battery ran completely flat in storage), tell your technical contact or set the correct date before continuing. Phones will refuse to connect if the laptop's calendar is wrong.

---

## Step 3: Turn on your Event and get the Guest QR code

1. Sign in to Hallspeak using the **Admin username and password** written on your kit card.
2. Either click an existing Event in the list, or click **New event** to create one:
   - Give the event a name (for example, *Sunday Morning* or *Main Hall*).
   - Add each translation language you need under **Channels** (for example, *English*, *Spanish*).
3. **Turn ON the switches** (both are off by default!):
   - Switch **Event enabled** to **ON**
   - Switch **each Language channel** you are using to **ON**
4. **Create the Guest QR code**:
   - Look at the **6-digit PIN** shown on the event page (for example, `900 272`).
   - Minimize or move Firefox aside, double-click **Guest QR Code** on the laptop Desktop, type those 6 digits, and press **OK**.
   - An image file (`Guest-QR-....png`) opens on screen and is saved to the Desktop. Display it on a screen, copy it to a slide, or print it next to the Wi‑Fi sign.

---

## Step 4: Set up the Interpreter (Speaker Studio)

### Option A: Interpreter speaks right into the kit laptop

1. On the Event page in Hallspeak, find the language channel and click **Open speaker studio** (or the speaker link).
2. If Firefox asks to use the microphone, click **Allow**.
3. Open the **Audio settings / Microphone** dropdown on the page and choose the **USB Headset** *(do not use "Built-in Audio", which picks up laptop fan noise)*.
4. Click **Go live**.
5. Speak normally into the headset mic. You should see the green **Input level** bar moving and **ON AIR** at the top left.
   - Use the **Mute** button anytime you need to cough or pause; muting keeps listeners connected.
   - You can close the laptop lid partway or all the way if needed; the laptop is configured not to fall asleep.

### Option B: Interpreter uses a separate laptop (Switch Port 4)

1. Plug the interpreter's laptop into **Switch Port 4** with a network cable (and plug the USB headset into their laptop).
2. On the kit laptop's Event page, copy the channel's **Speaker link** (`https://10.10.10.10/events/...?...speaker_code=...`) and open that exact `https://` address on the interpreter's laptop.
3. On the interpreter's browser, click **Advanced → Proceed / Accept Risk** once on the security prompt, allow the microphone, select the USB headset, and click **Go live**.

---

## Step 5: How guests listen (test with one phone before doors open!)

Put out your Wi‑Fi sign and Event QR code. Guests do three things on their own phones with headphones plugged in:

1. **Join the Wi‑Fi network** shown on your sign.
   - **Important:** Because this Wi‑Fi has no internet, phones will pop up *"This network has no internet access, Keep Wi‑Fi connection?"*. Guests **must tap Keep / Always Connect** (or turn off Mobile Data while listening).
2. **Scan the Guest QR code** with their phone camera and tap the link.
3. **Pick their language** and tap the big **Play** button.

Test this yourself on one phone before the event starts: speak into the headset and confirm you hear yourself clearly on the phone.

---

## Step 6: After the event (pack up)

1. In the Speaker Studio, click **End broadcast**.
2. In the Admin Event page, switch **Event enabled** back to **OFF** (optional, if reusing the same event next time).
3. Shut down the laptop cleanly: click **Applications (top-left corner) → Log Out → Shut Down**, and wait until the laptop lights go completely out.
4. Switch off the power strip, unplug the cables, and coil everything back into the box.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| **Guest's phone says "Site can't be reached" (`ERR_CONNECTION_ABORTED` / timeout)** | Two common causes: (1) their phone ignored the offline Wi‑Fi and routed `10.10.10.10` over 4G/5G (have them **turn off Mobile Data** or tap *Stay connected / Keep Wi‑Fi* in Wi‑Fi settings), or (2) an in-app QR scanner opened `https://` instead of `http://` (open `http://10.10.10.10/events/<PIN>` in Chrome or Safari via the **Guest QR Code** Desktop shortcut). |
| **Guest's phone shows a "Connection is not private" warning** | Make sure you used the **Guest QR Code** button on the laptop Desktop (which creates an `http://` code with no warning), rather than copying the `https://` bar from Firefox. Or tap *Advanced / Show Details → Proceed / Visit Website*. |
| **Guest sees the language page, but it says "Offline"** | Check two things on the laptop: (1) both the **Event** switch and the **Language** switch are turned **ON** in Admin, and (2) the interpreter clicked **Go live** and sees the green **ON AIR** badge. |
| **Audio cuts out or crackles at the back of the hall** | Move the **WAP** **higher up** (above head height) and away from walls or metal racks. People's bodies block Wi‑Fi when the unit sits low on a table. |
| **Listeners hear loud fan noise or hum** | In the Speaker Studio microphone dropdown, switch from *Built-in Audio* to the **USB Headset**. |
| **Firefox on the laptop won't sign in or says unable to connect** | Make sure all 3 network cables are clicked into Switch Ports 1, 2, and 3, wait 30 seconds, and double-click **Hallspeak Admin** on the Desktop (never type `:3000` at the end of the address). |
