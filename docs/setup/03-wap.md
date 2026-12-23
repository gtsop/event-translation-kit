# Step 3: Wireless Access Point (WAP)

## Supported hardware

- **TP-Link TL-WA1201** (`hardware/wap/wa1201`)

Select **WAP** in `sudo ./kit.py` and press `f` (or press `x` in `kit.py` while **WAP** is highlighted to factory-reset an already initialized unit first). You can also run `configure-wap.py` directly from the terminal. No browser is needed.

## 1. Connect the WAP
    
1. Power the WAP (`12V DC barrel` on the TL-WA1201; check that the rear physical `ON/OFF` button is pressed in and the Power LED is lit).
2. Connect the WAP `LAN` port either directly to the laptop Ethernet port or to **Port 3** of the kit Ethernet switch.
   - **Brand-new or physically reset unit**: `configure-wap.py` locates it automatically whether it fell back to `192.168.0.254`, is still running TP-Link Smart IP DHCP discovery, or leased a `10.10.10.x` address from the kit router.
   - **Previously used unit (admin password known)**: select **WAP** and press `x` in `kit.py` (or pass `--reset` below) to factory-wipe NVRAM programmatically.
   - **Previously used unit (forgotten password or unknown subnet)**: run `sudo ./configure-wap.py` as normal; it sniffs Layer-2 ARP/DHCP traffic for non-standard subnets and, if locked out or unreachable, walks you step-by-step through cable checks and a verified 8-10 second rear pinhole reset.

## 2. Run WAP setup

With the laptop connected to home/office Wi-Fi (optional, used to check and cache official WAP firmware; `192.168.0.0/24` home Wi-Fi networks are kept isolated via host routing), either select **WAP** in `sudo ./kit.py` and press `f`, or run directly:

```sh
cd ~/event-translation-kit/scripts
sudo ./configure-wap.py            # auto-discovers WAP and guides recovery if unreachable
sudo ./configure-wap.py --reset    # factory-wipe NVRAM first if reusing an initialized unit
```

Prompted in the terminal:

1. Choose a new WAP admin password (`8-32` ASCII characters, no spaces), or enter the current admin password if the unit is already initialized (press Enter if unknown to launch the guided pinhole reset).
2. Choose the hall Wi-Fi WPA2 password (`8-63` ASCII characters; record `10-12` readable characters for the printed audience Wi-Fi sign). When re-running against an already configured WAP, press Enter to keep the existing Wi-Fi password.

`configure-wap.py` is idempotent (pass `--skip-update` to skip the online firmware check, or `--fw FILE.bin` / `--fw FILE.zip` to flash a downloaded image); for `wa1201` it performs:

- **Auto-discovery & guided recovery**: pauses NetworkManager interference on the wired port during link bounces, probes `10.10.10.2`, `192.168.0.254`, the router DHCP pool (`10.10.10.x`), and passive Layer-2 ARP/DHCP frames, and steps through interactive link, cable, password, or timed reset checks whenever physical action is needed.
- **Protocol auto-detection**: supports `TL-WA1201` `LuCI` (V1/V2) and `MERProxy/TDDP` (V3) HTTP APIs (with guided step-by-step browser fallback if a newer firmware web stack is encountered).
- **Programmatic reset (`--reset`) & first-boot init**: wipes NVRAM back to factory defaults when requested, waits for reboot across both `192.168.0.254` and router DHCP leases, and sets the initial admin password over HTTP.
- **Firmware**: reads the unit's hardware version and region code (`EU` / `US`), downloads and caches newer matching firmware if available, validates hardware compatibility, and flashes over HTTP.
- **Operation Mode & 5 GHz radio**: switches to **Access Point** mode, disables Smart Connect and **2.4 GHz** (keeping audience phones off congested 2.4 GHz at range), and configures **5 GHz** (`Hallspeak-Audio`, `WPA2-PSK / AES`, `802.11a/n/ac`, **`40 MHz`** width, non-DFS channel **`36`**, **High** transmit power).
- **Airtime, isolation & DHCP**: disables **WPS**, **Captive Portal**, **Guest Wi-Fi**, and the WAP's internal **DHCP server**, and enables **WMM**, **Short GI**, and **AP Isolation**.
- **Static LAN IP & verification**: moves the WAP to **`10.10.10.2/24`** (gateway `10.10.10.1`), cleans up temporary setup routes/IPs, restores NetworkManager on `10.10.10.10/24`, and logs back in at `http://10.10.10.2` to verify every setting.
