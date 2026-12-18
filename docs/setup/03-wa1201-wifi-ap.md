# Step 3 — Set up the TP-Link TL-WA1201

Take **only the TL-WA1201**, its power adapter (and passive PoE injector if included), and a computer to configure it.

## 1. Connect to the factory admin panel

Out of the box, the TL-WA1201 has no DHCP server of its own or uses fallback IP **`192.168.0.254`**. Easiest way in:

1. Plug power into the TL-WA1201 and wait ~45 seconds for the Wi‑Fi LEDs to light solidly.
2. Either:
   - **Wired (cleanest)**: plug an Ethernet cable directly from your laptop to the WA1201, temporarily set your laptop's wired IPv4 to manual `192.168.0.100` / mask `255.255.255.0`, and open **`http://192.168.0.254`**.
   - **Wireless**: join the default TP-Link SSID printed on the sticker on the underside of the WA1201 using the printed PIN/password, and open **`http://tplinkap.net`** or **`http://192.168.0.254`**.
3. Create a **strong admin password** when prompted (guests on the hall Wi‑Fi can reach `10.10.10.2` if they type it into a browser).

## 2. Set Operation Mode and 5 GHz Wi‑Fi

1. **Operation Mode**: select **Access Point** (not Router, Range Extender, Client, or Multi-SSID).
2. **Wireless → Wireless Settings**:
   - **2.4 GHz**: **Uncheck Enable Wireless Radio** (turn 2.4 GHz **OFF**). Keeping guests exclusively on 5 GHz prevents phones at the back of the hall from dropping onto crowded 2.4 GHz and losing audio packets.
   - **5 GHz**: **Enable Wireless Radio**
     - **Network Name (SSID)**: pick a clear name for guests, e.g. `Hallspeak-Audio`
     - **Security**: **WPA/WPA2-Personal**, Version **WPA2-PSK**, Encryption **AES**
     - **Password**: choose an easy-to-type 10–12 character password for guests (write it down — you will print it on the hall Wi‑Fi card)
     - **Mode**: `802.11a/n/ac mixed`
     - **Channel Width**: **`40 MHz`** (do not leave on Auto/80 MHz — 60 audio streams take less than 4 Mbps total; 40 MHz reaches further through a crowded room and leaves clean spectrum if you add a second AP later)
     - **Channel**: **`36`** (or `40` / `44` / `48`). **Never use Auto or DFS channels (`52–144`)** — radar events on DFS channels force the AP silent for 60 seconds mid-event.
     - **Transmit Power**: **High**
   - Save wireless settings.

## 3. Security and airtime settings

1. **Wireless → WPS**: **Disable WPS**.
2. **Wireless → Captive Portal**: make sure **Portal** is **Disabled** (captive portals force phones into stripped-down popup browsers where audio stops as soon as the screen locks).
3. **Wireless → Wireless Advanced** (if shown on your hardware revision):
   - **WMM**: **Enabled**
   - **AP Isolation**: **Enabled** (blocks phone-to-phone traffic and cuts wireless broadcast clutter while still allowing phones to talk to the wired X201 server — you will verify this in Step 5).

## 4. Set Static IP `10.10.10.2` (do this last)

Once you save this IP change, `192.168.0.254` stops responding until the kit is assembled in Step 5.

1. Go to **Network** (or **LAN**):
   - **Type**: **Static IP**
   - **IP Address**: `10.10.10.2`
   - **Subnet Mask**: `255.255.255.0`
   - **Default Gateway**: `10.10.10.1`
2. Click **Save** and wait 30 seconds for the AP to reboot/apply.
3. If you temporarily changed your laptop's wired IP to `192.168.0.100` in step 1, switch it back now (on the X201, reactivate the `hallspeak-lan` `10.10.10.10` profile).

## 5. Label and set aside

 Note the voltage on the WA1201 power adapter (**12V** barrel plug) — never mix it up with the Netgear switch's adapter! Put clear labels on:
- WA1201 body: **`Wi‑Fi AP (10.10.10.2) → Switch Port 3 | SSID: Hallspeak-Audio`**
- Passive PoE injector (if packing it for high mounting): label **`AP` side** vs **`Switch Port 3` (LAN) side**
- Power brick: **`12V — TP-Link Wi‑Fi AP ONLY`**

Move on to [Step 4 — Netgear GS305v3 & labels](04-gs305-switch-and-labels.md).
