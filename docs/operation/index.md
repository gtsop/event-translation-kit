# Hallspeak Event Operator Guide

This kit creates its **own private Wi‑Fi network** for live translation in the hall. It does **not** need venue Wi‑Fi or an internet connection.

Allow **15 minutes** before guests arrive to set everything up and test with one phone.

---

## What is in the box

1. **ThinkPad X201 laptop** + Lenovo charger *(runs the translation system)*
2. **White TP-Link Wi‑Fi unit** (`TL-WA1201`) + **12V** power adapter *(creates the hall Wi‑Fi)*
3. **Small dark-blue metal Netgear box** (`GS305v3`) + **5V** power adapter *(5-port cable hub)*
4. **Small grey GL.iNet box** (`GL-AR750`) + **Micro-USB** power adapter *(hands out addresses to phones)*
5. **3 labeled network cables** (1 short, 1 medium, 1 long)
6. **USB headset** *(for the interpreter)*
7. **Power strip** and printed **Wi‑Fi signs**

> **Check the power labels before plugging in!**  
> The white TP-Link Wi‑Fi unit (`12V`) and the small metal Netgear switch (`5V`) both have round power plugs. Always match the label on the cord to the label on the box.

---

## Step 1 — Place the gear and plug in the network cables

1. **Put the white TP-Link Wi‑Fi unit up high** — on a shelf, tall stand, or windowsill with a clear view of the seats (not hidden under a table or behind laptops). Run the **long network cable** from it back to your table.
2. Put the **ThinkPad**, the **metal Netgear switch**, and the **grey GL.iNet router** on your table near the power strip.
3. Plug the **3 network cables** into the numbered ports on the **metal Netgear switch**:
   - **Switch Port 1 (`1: ROUTER`)** ↔ **`LAN1`** port on the grey GL.iNet router *(leave its `WAN` port empty)*
   - **Switch Port 2 (`2: SERVER`)** ↔ network port on the **ThinkPad laptop**
   - **Switch Port 3 (`3: WIFI`)** ↔ **white TP-Link Wi‑Fi unit** *(if using the small white PoE power block on the cable, `LAN` goes to Switch Port 3 and `PoE` goes to the TP-Link)*
4. Plug the **USB headset** into any USB port on the ThinkPad.

*(Optional: if an interpreter brought their own laptop with an Ethernet adapter, plug their laptop into **Switch Port 4**.)*

---

## Step 2 — Turn everything on

1. Plug all four power adapters into the power strip (**match each cord label to its box!**) and switch the power strip on.
2. Open the **ThinkPad** and press its **Power** button.
3. After about a minute, the desktop appears and **Firefox** opens the Hallspeak sign-in page automatically.
   - *If Firefox did not open on its own, double-click **Hallspeak Admin** on the Desktop.*
4. **Quick check — glance at the date and time** in the corner of the ThinkPad screen.
   - If the date or year is wrong (because the laptop battery ran completely flat in storage), tell your technical contact or set the correct date before continuing — phones will refuse to connect if the laptop's calendar is wrong.

---

## Step 3 — Turn on your Event and get the Guest QR code

1. Sign in to Hallspeak using the **Admin username and password** written on your kit card.
2. Either click an existing Event in the list, or click **New event** to create one:
   - Give the event a name (for example, *Sunday Morning* or *Main Hall*).
   - Add each translation language you need under **Channels** (for example, *English*, *Spanish*).
3. **Turn ON the switches** (both are off by default!):
   - Switch **Event enabled** to **ON**
   - Switch **each Language channel** you are using to **ON**
4. **Create the Guest QR code**:
   - Look at the **6-digit PIN** shown on the event page (for example, `900 272`).
   - Minimize or move Firefox aside, double-click **Guest QR Code** on the ThinkPad Desktop, type those 6 digits, and press **OK**.
   - An image file (`Guest-QR-....png`) opens on screen and is saved to the Desktop — display it on a screen, copy it to a slide, or print it next to the Wi‑Fi sign.

---

## Step 4 — Set up the Interpreter (Speaker Studio)

### Option A: Interpreter speaks right into the ThinkPad

1. On the Event page in Hallspeak, find the language channel and click **Open speaker studio** (or the speaker link).
2. If Firefox asks to use the microphone, click **Allow**.
3. Open the **Audio settings / Microphone** dropdown on the page and choose the **USB Headset** *(do not use "Built-in Audio", which picks up laptop fan noise)*.
4. Click **Go live**.
5. Speak normally into the headset mic — you should see the green **Input level** bar moving and **ON AIR** at the top left.
   - Use the **Mute** button anytime you need to cough or pause; muting keeps listeners connected.
   - You can close the ThinkPad lid partway or all the way if needed — the laptop is configured not to fall asleep.

### Option B: Interpreter uses a separate laptop (Switch Port 4)

1. Plug the interpreter's laptop into **Switch Port 4** with a network cable (and plug the USB headset into their laptop).
2. On the ThinkPad Event page, copy the channel's **Speaker link** (`https://10.10.10.10/events/...?...speaker_code=...`) and open that exact `https://` address on the interpreter's laptop.
3. On the interpreter's browser, click **Advanced → Proceed / Accept Risk** once on the security prompt, allow the microphone, select the USB headset, and click **Go live**.

---

## Step 5 — How guests listen (test with one phone before doors open!)

Put out your Wi‑Fi sign and Event QR code. Guests do three things on their own phones with headphones plugged in:

1. **Join the Wi‑Fi network** shown on your sign.
   - **Important:** Because this Wi‑Fi has no internet, phones will pop up *"This network has no internet access — Keep Wi‑Fi connection?"*. Guests **must tap Keep / Always Connect** (or turn off Mobile Data while listening).
2. **Scan the Guest QR code** with their phone camera and tap the link.
3. **Pick their language** and tap the big **Play** button.

Test this yourself on one phone before the event starts: speak into the headset and confirm you hear yourself clearly on the phone.

---

## Step 6 — After the event (pack up)

1. In the Speaker Studio, click **End broadcast**.
2. In the Admin Event page, switch **Event enabled** back to **OFF** (optional, if reusing the same event next time).
3. Shut down the ThinkPad cleanly: click **Applications (top-left corner) → Log Out → Shut Down**, and wait until the laptop lights go completely out.
4. Switch off the power strip, unplug the cables, and coil everything back into the box.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| **Guest's phone says "Site can't be reached" or keeps loading** | Their phone ignored the offline Wi‑Fi and stayed on 4G/5G. Have them **turn off Mobile Data** (or tap *Keep Wi‑Fi connection* in Wi‑Fi settings) and scan the QR again. |
| **Guest's phone shows a "Connection is not private" warning** | Make sure you used the **Guest QR Code** button on the ThinkPad Desktop (which creates an `http://` code with no warning), rather than copying the `https://` bar from Firefox. Or tap *Advanced / Show Details → Proceed / Visit Website*. |
| **Guest sees the language page, but it says "Offline"** | Check two things on the ThinkPad: (1) both the **Event** switch and the **Language** switch are turned **ON** in Admin, and (2) the interpreter clicked **Go live** and sees the green **ON AIR** badge. |
| **Audio cuts out or crackles at the back of the hall** | Move the white TP-Link Wi‑Fi box **higher up** (above head height) and away from walls or metal racks. People's bodies block Wi‑Fi when the box sits low on a table. |
| **Listeners hear loud fan noise or hum** | In the Speaker Studio microphone dropdown, switch from *Built-in Audio* to the **USB Headset**. |
| **Firefox on the ThinkPad won't sign in or says unable to connect** | Make sure all 3 network cables are clicked into Switch Ports 1, 2, and 3, wait 30 seconds, and double-click **Hallspeak Admin** on the Desktop (never type `:3000` at the end of the address). |
