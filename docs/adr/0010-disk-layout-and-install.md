# 10. Disk layout & install (disko + LUKS + nixos-anywhere)

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

The install must be reproducible (it's the template for meglaptop), encrypted (a laptop
gets lost/stolen), and driven onto a Wi-Fi-only Surface from NixMain.

## Decision

- **disko** (declarative, by stable disk-id `nvme-eui.ace42e00054fd726`):
  - GPT → **1 GiB vfat ESP** (`/boot`) + **LUKS** (`cryptroot`) → **btrfs** subvolumes
    `@`→`/`, `@home`→`/home`, `@nix`→`/nix`, `@log`→`/var/log` (`compress=zstd,noatime,
    discard=async`). Mirrors the prior Arch layout. No swap partition — **zram** (ADR-0011).
- **LUKS**: passphrase prompt at boot for now; install-time passphrase via
  `nixos-anywhere --disk-encryption-keys /tmp/disk.key …`. TPM2 auto-unlock + Secure Boot
  is deferred (ADR-0012).
- **Install transport: `nixos-anywhere` from NixMain over the LAN via a USB-C Ethernet
  dongle**, kexec'ing the running Arch. Wired survives the kexec; Wi-Fi-only would drop
  the installer mid-copy. Wi-Fi creds for the *installed* system come via `--extra-files`
  (ADR-0006).
  - `nix run github:nix-community/nixos-anywhere -- --flake .#nixsurfer --extra-files ./extra-files --disk-encryption-keys /tmp/disk.key <(…) root@<dongle-LAN-IP>`
  - Do **not** pass `--generate-hardware-config` (hardware-configuration.nix is
    hand-authored; filesystems are owned by disko).
- **GATED — destructive:** wipes the only disk. Daniel confirmed nixsurfer holds **no
  persistent data**, so the wipe is safe; still requires an explicit go before running.

## Consequences

- A second machine (meglaptop) reinstalls from the same disko + nixos-anywhere flow,
  swapping disk-id/hostname.
- LUKS adds a boot passphrase until ADR-0012; acceptable for a personal laptop.

## Alternatives considered

- **No encryption.** Rejected: laptop theft.
- **ext4 root / ZFS.** btrfs subvolumes chosen to mirror the prior layout and stay light
  on 8 GB; ZFS is overkill here.
- **Boot a NixOS USB / install locally on the Surface.** Viable fallbacks if no dongle;
  the dongle + nixos-anywhere from NixMain is the chosen path (ADR discussion).
