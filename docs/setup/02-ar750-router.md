# Step 2 — GL.iNet GL-AR750

Configure the GL-AR750 from a computer with DHCP enabled on Ethernet (if using the X201 from Step 1, switch NetworkManager back to DHCP temporarily, then re-enable `hallspeak-lan` afterward).

## 1. Factory reset

1. Power the GL-AR750 via its **5V / 2A Micro-USB** port (`WAN` empty) and wait ~1 minute until fully booted. Do not hold Reset during power-on (that enters U-Boot recovery).
2. Hold the bottom **Reset** button for ~10 seconds until the power LED shifts from slow blinking to rapid blinking (~4 Hz), then release.
3. Wait ~1–2 minutes for it to reboot to `192.168.8.1`.

## 2. Admin password and LuCI install

Current AR750 firmware omits LuCI to save flash; connect `WAN` to the internet once to install it.

1. Connect your computer to **`LAN1`**, open **`http://192.168.8.1`**, choose a language, and set an admin password.
2. Connect your home/office network to **`WAN`** and wait for **Internet** to show connected. (Optionally install firmware updates under **System → Upgrade** first.)
3. Go to **More Settings → Advanced** and click **Install LuCI** (refresh the repository first if prompted).
4. Verify **`http://192.168.8.1/cgi-bin/luci`** opens and accepts `root` + your admin password, then **unplug `WAN`**. Leave `WAN` empty from here on.

## 3. Disable radios and unused services

In the main GL.iNet UI (`http://192.168.8.1`):

1. **Wireless**: turn **OFF** 2.4 GHz, 5 GHz, and Guest Wi‑Fi.
2. **Internet**: disable **Repeater** auto-scan.
3. **Applications / VPN / More Settings**:
   - Disable **GoodCloud**, **Dynamic DNS**, **UPnP**, and any VPN/Tor/AdGuard services.
   - **Toggle Button Settings**: set the physical side switch to **No function**.

## 4. Offline DNS and IPv6 (LuCI)

With `WAN` unplugged, phones still query OS connectivity-check domains; `no-resolv` makes `dnsmasq` return immediate `NXDOMAIN` (`<1 ms`) instead of stalling on upstream timeouts.

In LuCI (`http://192.168.8.1/cgi-bin/luci`):

1. **Network → DHCP and DNS**:
   - **General Settings**:
     - Local server: `/lan/` · Local domain: `lan`
     - Enable **Domain required** and **Bogus private reverse lookups**
     - **Addresses**: add `/hallspeak.lan/10.10.10.10` *(plus `/hall.example.com/10.10.10.10` if using a custom certificate; never add wildcard `/#/10.10.10.10`, which triggers OS captive-portal mini-browsers that suspend audio)*
   - **Resolv and Hosts Files**: enable **Ignore resolve file** (`no-resolv`).
   - **Save & Apply**.
2. **Network → Interfaces → LAN → Edit → DHCP Server → IPv6 Settings**: set Router Advertisement and DHCPv6 to **Disabled** → **Save & Apply**.
3. **System → Administration**: disable SSH password login (or disable the LAN Dropbear instance).

## 5. LAN IP and DHCP pool (apply last)

In the GL.iNet UI (**More Settings → LAN IP**) or LuCI (**Network → Interfaces → LAN**):

- **IPv4 address**: `10.10.10.1`
- **Netmask**: `255.255.255.0`
- **DHCP range**: `10.10.10.50` – `10.10.10.250`, lease time `2h`

Apply (this drops `192.168.8.1`), wait ~30 seconds, and unplug `LAN1`.
