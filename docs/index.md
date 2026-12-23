# Hallspeak Field Kit

**Offline live translation in a box**: [Laptop](setup/01-laptop.md) · [Router](setup/02-router.md) · [WAP](setup/03-wap.md) · [Switch](setup/04-switch-and-labels.md) (private 5 GHz Wi-Fi, no venue internet required).

## Guides

| Guide | Audience | Summary |
|-------|----------|---------|
| **[One-time hardware setup](setup/index.md)** | Kit builder / technician | Provision the [laptop](setup/01-laptop.md), [router](setup/02-router.md), [WAP](setup/03-wap.md), [switch](setup/04-switch-and-labels.md), and [bench test](setup/05-bench-test-and-expansion.md) using `sudo ./kit.py`. |
| **[Event operator guide](operation/index.md)** | Day-of hall operator | Place the gear, power on, enable the event, generate a guest QR code, and go live ~15 minutes before doors open. |
| **[Quick card (print)](operation/quick-card.md)** | Inside kit lid | One-page checklist to print, fill in, and tape inside the kit case. |

## Supported hardware

| Role | Supported model | Driver | Setup step |
|------|-----------------|--------|------------|
| **Laptop** | Lenovo ThinkPad X201 | `hardware/laptop/x201` (`X201LaptopDriver`) | [1. Laptop](setup/01-laptop.md) |
| **Router** | GL.iNet GL-AR750 | `hardware/router/ar750` (`Ar750RouterDriver`) | [2. Router](setup/02-router.md) |
| **WAP** | TP-Link TL-WA1201 | `hardware/wap/wa1201` (`Wa1201WapDriver`) | [3. WAP](setup/03-wap.md) |
| **Switch** | Netgear GS305v3 | `hardware/switch/gs305v3` (`Gs305v3SwitchDriver`) | [4. Switch & labels](setup/04-switch-and-labels.md) |
