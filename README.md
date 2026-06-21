# archsurfer

NixOS configuration for **archsurfer** — a Microsoft Surface Pro 7+ (Intel Core i5-1135G7,
Tiger Lake), migrated from Arch Linux via
[`nixos-anywhere`](https://github.com/nix-community/nixos-anywhere).

Flake host: `nixosConfigurations.archsurfer` — NixOS 26.05, `x86_64-linux`.

## Files

| File | Purpose |
|------|---------|
| `flake.nix` | Inputs (nixpkgs 26.05, nixos-hardware, disko) + the `archsurfer` host. |
| `configuration.nix` | System: systemd-boot, GNOME/Wayland, German keyboard, NetworkManager, users, SSH, zram. |
| `hardware-configuration.nix` | Kernel modules, Intel microcode, platform (hand-authored from a live audit). |
| `disko.nix` | Disk layout — wipes the NVMe and creates the ESP + btrfs subvolumes. |

The Surface kernel/firmware/quirks come from `nixos-hardware`'s `microsoft-surface-pro-intel`
module, wired up in `flake.nix`. Disk: single 128 GB NVMe → 1 GiB FAT32 ESP (`/boot`) + btrfs
root with subvolumes `@`→`/`, `@home`→`/home`, `@nix`→`/nix`, `@log`→`/var/log` (zstd). No
swap partition (zram instead).

## Install (from the machine that has nixos-anywhere)

> **This wipes the Surface's only disk.** Back up `/home` first.

1. Make the target (this Surface) reachable as `root` over SSH — either boot it from a NixOS
   installer image, or let nixos-anywhere kexec the running system (see the nixos-anywhere docs).
2. Stage Wi-Fi credentials in `./extra-files` (next section) so the box comes back online.
3. Run:

   ```sh
   nix run github:nix-community/nixos-anywhere -- \
     --flake .#archsurfer \
     --extra-files ./extra-files \
     root@<TARGET_IP>
   ```

   Do **not** pass `--generate-hardware-config`: `hardware-configuration.nix` is hand-authored
   and filesystems are owned by `disko.nix`.

## Wi-Fi credentials (do this, or you lose the box)

There is **no Ethernet port**. The installed system must join Wi-Fi on first boot or it's
unreachable (you'd have to log in on the Surface itself). Credentials are **not** committed —
inject them with `--extra-files`:

```sh
mkdir -p extra-files/etc/NetworkManager/system-connections
cat > extra-files/etc/NetworkManager/system-connections/home.nmconnection <<'EOF'
[connection]
id=home
type=wifi
[wifi]
ssid=YOUR_SSID
mode=infrastructure
[wifi-security]
key-mgmt=wpa-psk
psk=YOUR_WIFI_PASSWORD
[ipv4]
method=auto
[ipv6]
method=auto
EOF
chmod 600 extra-files/etc/NetworkManager/system-connections/home.nmconnection
```

NetworkManager auto-loads it at boot. `extra-files/` is git-ignored so the PSK never lands in
the repo.

## Before first login

`configuration.nix` sets a throwaway `initialPassword = "changeme"` for user `daniel`. Change
it immediately (`passwd`) — or better, set `hashedPassword` (`mkpasswd -m sha-512`) or an SSH
`authorizedKeys` entry before installing and drop the initial password.

## Still open

- **Encryption** — currently unencrypted. To add LUKS, wrap the btrfs partition in a `luks`
  content type in `disko.nix`. TPM2 is present if you later want auto-unlock / lanzaboote
  (Secure Boot is in setup mode).
- **Your packages & dotfiles** — `configuration.nix` ships only a seed package set.

---

Hardware: Surface Pro 7+ · UEFI + systemd-boot · Secure Boot setup-mode · TPM2 · unencrypted ·
8 GB RAM (zram, no disk swap) · Intel Iris Xe (`i915`) · single 128 GB NVMe · Wi-Fi-only (AX201).
