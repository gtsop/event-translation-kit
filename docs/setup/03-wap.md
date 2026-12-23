# Step 3: Wireless Access Point (WAP)

## Supported hardware

- **TP-Link TL-WA1201** (`hardware/wap/wa1201`)

## 1. Connect to the WAP admin UI

1. Power the WAP (`12V` DC barrel on the TL-WA1201) with no DHCP server attached and wait ~45 seconds for solid LEDs. (If previously configured, hold the rear **Reset** pinhole for ~8 seconds until LEDs flash.)
2. Connect via either:
   - **Ethernet from the laptop**: select **WAP** in `sudo ./kit.sh` and press `f` (which adds `192.168.0.100/24`, offers to open `http://192.168.0.254` in Firefox, and cleans up the temporary subnet once you press Enter after saving), or run directly:
     ```sh
     cd ~/event-translation-kit/scripts
     sudo ./configure-wap.sh
     ```
   - **Wi‑Fi** (*TL-WA1201 alternative*): join the default SSID/password printed on the bottom label and open **`http://tplinkap.net`**.
3. Set a WAP admin password when prompted.

## 2. Operation mode and 5 GHz radio

1. **Operation Mode**: **Access Point**.
2. **Wireless → Wireless Settings**:
   - **2.4 GHz**: **Disable** (keeps clients off congested 2.4 GHz at range).
   - **5 GHz**: **Enable**
     - **SSID**: `Hallspeak-Audio` (or your preferred hall name)
     - **Security**: WPA2-PSK / AES, 10–12 character password (record for the hall Wi‑Fi sign)
     - **Mode**: `802.11a/n/ac mixed`
     - **Channel Width**: **`40 MHz`** (better SNR than 80 MHz and leaves spectrum for a 2nd WAP; 60 streams use <4 Mbps total)
     - **Channel**: **`36`** (or `40` / `44` / `48`; **never** Auto or DFS `52–144`, where radar detection mutes the WAP for 60 s)
     - **Transmit Power**: **High**
   - Save.

## 3. Airtime and isolation

1. **Wireless → WPS**: **Disabled**.
2. **Wireless → Captive Portal**: **Disabled** (captive-portal webviews kill audio when phone screens lock).
3. **Wireless → Wireless Advanced** (if exposed by your firmware):
   - **WMM**: **Enabled**
   - **AP Isolation**: **Enabled** (blocks client-to-client Wi‑Fi traffic while allowing traffic to the wired laptop; verified in Step 5).

## 4. Static IP (apply last)

Under **Network / LAN**:

- **Type**: **Static IP**
- **IP Address**: `10.10.10.2`
- **Subnet Mask**: `255.255.255.0`
- **Default Gateway**: `10.10.10.1`

Save, wait ~30 seconds, and clear the temporary setup IP on the laptop:

```sh
sudo ./configure-wap.sh --done
```
