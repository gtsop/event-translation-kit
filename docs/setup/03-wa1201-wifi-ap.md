# Step 3 — TP-Link TL-WA1201

## 1. Connect to the admin UI

With no DHCP server attached, the TL-WA1201 defaults to **`192.168.0.254`**.

1. Power the WA1201 with its **12V** adapter and wait ~45 seconds for solid LEDs. (If previously configured, hold the rear **Reset** pinhole for ~8 seconds until LEDs flash.)
2. Connect via either:
   - **Ethernet**: on the X201, run `sudo ./setup-lan-ip.sh wa1201` in `~/event-translation-kit/scripts` (or set `192.168.0.100/24` manually on another PC) and open **`http://192.168.0.254`**, or
   - **Wi‑Fi**: join the default SSID/password printed on the bottom label and open **`http://tplinkap.net`**.
3. Set an admin password when prompted.

## 2. Operation mode and 5 GHz radio

1. **Operation Mode**: **Access Point**.
2. **Wireless → Wireless Settings**:
   - **2.4 GHz**: **Disable** (keeps clients off congested 2.4 GHz at range).
   - **5 GHz**: **Enable**
     - **SSID**: `Hallspeak-Audio` (or your preferred hall name)
     - **Security**: WPA2-PSK / AES, 10–12 character password (record for the hall Wi‑Fi sign)
     - **Mode**: `802.11a/n/ac mixed`
     - **Channel Width**: **`40 MHz`** (better SNR than 80 MHz and leaves spectrum for a 2nd AP; 60 streams use <4 Mbps total)
     - **Channel**: **`36`** (or `40` / `44` / `48` — **never** Auto or DFS `52–144`, where radar detection mutes the AP for 60 s)
     - **Transmit Power**: **High**
   - Save.

## 3. Airtime and isolation

1. **Wireless → WPS**: **Disabled**.
2. **Wireless → Captive Portal**: **Disabled** (captive-portal webviews kill audio when phone screens lock).
3. **Wireless → Wireless Advanced** (if exposed by your hardware revision):
   - **WMM**: **Enabled**
   - **AP Isolation**: **Enabled** (blocks client-to-client traffic on Wi‑Fi while allowing traffic to the wired X201; verified in Step 5).

## 4. Static IP (apply last)

Under **Network / LAN**:

- **Type**: **Static IP**
- **IP Address**: `10.10.10.2`
- **Subnet Mask**: `255.255.255.0`
- **Default Gateway**: `10.10.10.1`

Save and wait ~30 seconds. Run `sudo ./setup-lan-ip.sh reset` on the X201 (or restore your PC's Ethernet config) if you added `192.168.0.100` in §1.
