# archsurfer

NixOS configuration for **archsurfer** — a Microsoft Surface Pro 7+ (Intel Core i5-1135G7,
Tiger Lake) being migrated from Arch Linux via
[`nixos-anywhere`](https://github.com/nix-community/nixos-anywhere).

## Files

- **`disko.nix`** — disk layout. Single 128 GB NVMe, GPT, 1 GiB FAT32 ESP (`/boot`) +
  btrfs root with subvolumes `@`→`/`, `@home`→`/home`, `@nix`→`/nix`, `@log`→`/var/log`
  (zstd compression). No swap partition (zram is used instead).
- **`hardware-configuration.nix`** — kernel modules, Intel microcode, platform.
  Hand-authored from a live hardware audit; filesystems come from `disko.nix`, not here.

## ⚠️ Before applying

- **The target disk is wiped.** This Surface has a single SSD holding `/` and `/home` —
  back up `/home` to another machine first.
- **No Ethernet port** — the only NIC is Intel Wi-Fi 6 AX201. The installed config **must**
  set `hardware.enableRedistributableFirmware = true` (for `iwlwifi`) and ship Wi-Fi
  credentials, or the machine boots headless and unreachable.

## Still TODO

`flake.nix` and `configuration.nix` — bootloader (systemd-boot/UEFI), the
`microsoft-surface-pro-intel` hardware module (linux-surface kernel), networking, and users.

---

Hardware summary: Surface Pro 7+ · UEFI + systemd-boot · Secure Boot setup-mode · TPM2
present · currently unencrypted · 8 GB RAM · Intel Iris Xe (`i915`).
