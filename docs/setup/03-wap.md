# Step 3: Wireless Access Point (WAP)

## Supported hardware

- **TP-Link TL-WA1201** (`hardware/wap/wa1201`)

Select **WAP** in `sudo ./kit.py` and press `f` (or press `x` in `kit.py` while **WAP** is highlighted to factory-reset an already initialized unit first). You can also run `configure-wap.py` directly from the terminal. No browser is needed.

## 1. Connect the WAP to the laptop

1. Power the WAP with no DHCP server attached so a factory-default unit falls back to its setup IP (`192.168.0.254` on the TL-WA1201), and wait ~45 seconds until booted.
   - **Brand-new unit**: already factory-fresh.
   - **Previously used unit (admin password known)**: select **WAP** and press `x` in `kit.py` (or pass `--reset` below) to factory-wipe NVRAM programmatically.
   - **Previously used unit (locked out / forgotten password)**: perform a physical reset while powered on.
   - *TL-WA1201 note*: power via its **12V DC barrel** jack; for a physical reset, hold the rear **Reset** pinhole for ~8 seconds until the LEDs flash, then wait ~60 seconds.
2. Plug an Ethernet cable directly from the laptop into the WAP's `LAN` port.

## 2. Run headless WAP setup

With the laptop connected to home/office Wi-Fi (so the driver can check and cache official WAP firmware), either select **WAP** in `sudo ./kit.py` and press `f`, or run directly:

```sh
cd ~/event-translation-kit/scripts
sudo ./configure-wap.py            # brand-new, physically reset, or already on 10.10.10.2
sudo ./configure-wap.py --reset    # factory-wipe NVRAM first if reusing an initialized unit
```

Prompted in the terminal:

1. Choose a new WAP admin password (`8-32` ASCII characters), or enter the current admin password if the unit is already initialized.
2. Choose the hall Wi-Fi WPA2 password (`8-63` ASCII characters; record `10-12` readable characters for the printed audience Wi-Fi sign). When re-running against an already configured WAP, press Enter to keep the existing Wi-Fi password.

`configure-wap.py` is idempotent (pass `--skip-update` to skip the online firmware check, or `--fw FILE.bin` / `--fw FILE.zip` to flash a downloaded image); for `wa1201` it performs:

- **Protocol auto-detection**: supports both `TL-WA1201` firmware families (`LuCI` on V1/V2 and `MERProxy/TDDP` on V3, with or without AES+RSA session encryption) while binding HTTP sockets directly to the wired Ethernet interface.
- **Programmatic reset (`--reset`)**: wipes NVRAM back to factory defaults, waits for reboot at `192.168.0.254`, and re-initializes headlessly (skipped automatically if already factory-fresh).
- **First-boot init**: detects uninitialized factory state and sets the initial admin password over HTTP.
- **Firmware**: reads the unit's hardware version and region code (`EU` / `US`), downloads and caches newer matching firmware if available (skipping irreversible V3 OS-migration builds unless `--fw` is passed explicitly), validates hardware compatibility, and flashes over HTTP.
- **Operation Mode & 5 GHz radio**: switches to **Access Point** mode, disables Smart Connect and **2.4 GHz** (keeping audience phones off congested 2.4 GHz at range), and configures **5 GHz** (`Hallspeak-Audio`, `WPA2-PSK / AES`, `802.11a/n/ac`, **`40 MHz`** width, non-DFS channel **`36`**, **High** transmit power).
- **Airtime, isolation & DHCP**: disables **WPS**, **Captive Portal**, **Guest Wi-Fi**, and the WAP's internal **DHCP server** (preventing Smart IP DHCP races against the router at boot), and enables **WMM**, **Short GI**, and **AP Isolation**.
- **Static LAN IP & verification**: moves the WAP to **`10.10.10.2/24`** (gateway `10.10.10.1`), removes the temporary `192.168.0.100/24` setup IP from the laptop, and logs back in at `http://10.10.10.2` to verify every setting.

Unplug the Ethernet cable once the script reports verification complete at `10.10.10.2`. *(If you ever prefer manual browser setup instead, `sudo ./configure-wap.py --browser` adds the temporary subnet and `sudo ./configure-wap.py --done` removes it afterward.)*
