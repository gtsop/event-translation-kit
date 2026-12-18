# Step 2 — Set up the GL.iNet GL-AR750

Take **only the GL-AR750** and any laptop/PC with an Ethernet port (if using the X201 you already configured in Step 1, temporarily toggle NetworkManager back to *Automatic (DHCP)* for five minutes, then switch it back to the `hallspeak-lan` profile afterward).

## 1. Connect to the factory admin panel

1. Power the GL-AR750 using its **5V / 2A Micro-USB** power adapter. Leave the `WAN` port empty.
2. Plug an Ethernet cable from your computer into **`LAN1`** on the GL-AR750.
3. Open a browser to **`http://192.168.8.1`**.
4. Pick your language and set a **strong admin password** (guests on the hall Wi‑Fi share the `10.10.10.0/24` subnet and can reach the login screen if they guess the IP).

## 2. Turn off Wi‑Fi, repeater modes, and extra services

The GL-AR750 is only handling DHCP and local DNS. Keeping everything else off leaves its 128 MB RAM free and keeps its 5 GHz radio from interfering with the TP-Link access point.

1. **Wireless**: turn **OFF** both **2.4 GHz** and **5 GHz** Wi‑Fi (and Guest Wi‑Fi if shown).
2. **Internet**: make sure **Repeater** auto-scan is disabled so it never tries to join nearby Wi‑Fi networks.
3. **Applications / VPN / More Settings**:
   - Disable **GoodCloud**, **Dynamic DNS**, and **UPnP**.
   - Make sure no OpenVPN/WireGuard/Tor/AdGuard service is enabled.
   - Under **Toggle Button Settings** (for the physical slide switch on the side of the case), set it to **No function** so bumping the switch in the box cannot re-enable Wi‑Fi or a VPN.

## 3. Configure fast offline DNS (`dnsmasq`)

When the `WAN` port is empty in a hall, phones still query Apple/Google connectivity-check domains in the background. Setting `no-resolv` makes `dnsmasq` return an immediate "not found" (`<1 ms`) instead of hanging for 5–15 seconds waiting on a dead internet connection.

1. In the GL.iNet menu, click **More Settings → Advanced** to open **LuCI** (log in with `root` and the admin password you set in step 1).
2. Go to **Network → DHCP and DNS**:
   - **General Settings** tab:
     - Local server: `/lan/`
     - Local domain: `lan`
     - Check **Domain required** and **Bogus private reverse lookups**
     - Under **Addresses**, add: `/hallspeak.lan/10.10.10.10`  
       *(If you set up a Let's Encrypt cert on your own domain, e.g. `hall.example.com`, add `/hall.example.com/10.10.10.10` here too. Never add a wildcard `/#/10.10.10.10` — spoofing all domains opens OS captive-portal mini-browsers that break background audio.)*
   - **Resolv and Hosts Files** tab:
     - Check **Ignore resolve file** (`no-resolv`).
   - Click **Save & Apply**.
3. While in LuCI:
   - **Network → Interfaces → LAN → Edit → DHCP Server → IPv6 Settings**: set Router Advertisement and DHCPv6 to **Disabled**, then **Save & Apply**.
   - **System → Administration**: disable SSH password login (or disable the Dropbear SSH instance on LAN once you finish setup).

## 4. Change the LAN IP and DHCP pool (do this last)

Changing the router's IP disconnects your browser from `192.168.8.1`, so do this as the final step:

1. Return to the main GL.iNet tab → **More Settings → LAN IP** (or stay in LuCI → **Network → Interfaces → LAN**):
   - **Router IP Address**: `10.10.10.1`
   - **Subnet Mask**: `255.255.255.0`
   - **DHCP Start**: `10.10.10.50`
   - **DHCP End**: `10.10.10.250`
   - **Lease Time**: `2h` (or `120m`)
2. Click **Apply**. Wait 30 seconds for it to apply, then unplug your Ethernet cable.

## 5. Label and set aside

Put labels on the router and its Micro-USB power adapter:
- Router top/bottom: **`Router (10.10.10.1) — LAN1 → Switch Port 1 | Leave WAN Empty`**
- Power brick: **`5V Micro-USB — GL-AR750 Router`**

Set the AR750 aside and move on to [Step 3 — TL-WA1201](03-wa1201-wifi-ap.md).
