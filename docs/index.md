# Hallspeak Field Kit

**Offline live translation in a box**: Laptop · Router · WAP · Switch (private 5 GHz Wi-Fi, no venue internet required).

## Sections

| Guide | Audience | Summary |
|-------|----------|---------|
| **[One-time hardware setup](setup/index.md)** | Kit builder / technician | Provision the laptop, router, WAP, and switch once using `sudo ./kit.py` (`hardware/` Python driver classes + `hallspeak_kit/` core). |
| **[Event operator guide](operation/index.md)** | Day-of hall operator | Place the gear, power on, enable the event, generate a guest QR code, and go live ~15 minutes before doors open. |
| **[Quick card (print)](operation/quick-card.md)** | Inside kit lid | One-page checklist to print, fill in, and tape inside the kit case. |

## Supported hardware

| Role | Supported model | Driver class |
|------|-----------------|--------------|
| **Laptop** | Lenovo ThinkPad X201 | `hardware.laptop.x201` (`X201LaptopDriver`) |
| **Router** | GL.iNet GL-AR750 | `hardware.router.ar750` (`Ar750RouterDriver`) |
| **WAP** | TP-Link TL-WA1201 | `hardware.wap.wa1201` (`Wa1201WapDriver`) |
| **Switch** | Netgear GS305v3 | `hardware.switch.gs305v3` (`Gs305v3SwitchDriver`) |
