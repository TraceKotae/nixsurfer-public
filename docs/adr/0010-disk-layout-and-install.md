# 10. Disk layout & install (disko + nixos-anywhere, no encryption)

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

The install must be reproducible (it's the template for meglaptop) and driven onto the Surface
from NixMain. The machine holds **no persistent data** (it's a service consumer — ADR-0008;
state like NetBird identity re-enrolls), so it can be wiped freely.

On encryption: **Daniel's explicit, emphatic decision is NO at-rest encryption** anywhere in
the fleet. The rationale fits the fleet purpose: these are laptops for *unexperienced users*
holding nothing worth protecting, and a LUKS boot passphrase is a real usability and lockout
burden — for mum's meglaptop especially, a forgotten passphrase means a bricked machine and a
support call. "Beauty through simplicity" wins over a theft-protection that guards no data.

## Decision

- **disko** (declarative, by stable disk-id `nvme-eui.ace42e00054fd726`):
  - GPT → **1 GiB vfat ESP** (`/boot`) + **plain btrfs** subvolumes `@`→`/`, `@home`→`/home`,
    `@nix`→`/nix`, `@log`→`/var/log` (`compress=zstd,noatime,discard=async`). Mirrors the prior
    Arch layout. **No LUKS, no dm-crypt, no encrypted ZFS.** No swap partition — **zram**
    (ADR-0011).
- **Install transport: `nixos-anywhere` from NixMain over the LAN via a USB-C Ethernet
  dongle**, kexec'ing the running Arch. Wired survives the kexec; Wi-Fi-only would drop the
  installer mid-copy. (Wi-Fi credentials are not needed for the install — the dongle carries
  it; Wi-Fi can be added later as a normal NetworkManager connection.)
  - `nix run github:nix-community/nixos-anywhere -- --flake .#nixsurfer --extra-files ./extra-files root@<dongle-LAN-IP>`
  - No `--disk-encryption-keys` (nothing is encrypted).
  - Do **not** pass `--generate-hardware-config` (hardware-configuration.nix is hand-authored;
    filesystems are owned by disko).
- **GATED — destructive:** wipes the only disk. Safe (no persistent data) but still requires an
  explicit go before running.

## Consequences

- A second machine (meglaptop) reinstalls from the same disko + nixos-anywhere flow, swapping
  disk-id/hostname.
- No boot passphrase: the machine boots straight to GDM — the simplest, lowest-support path,
  and the right default for an unexperienced user.
- A lost/stolen laptop exposes its disk contents. Accepted: there is no sensitive data at rest
  (the on-disk deploy key is read-only-config; the logs key only writes `fleet-logs`; neither
  unlocks anyone else's secrets — ADR-0006/0007).

## Alternatives considered

- **LUKS full-disk encryption (with a boot passphrase, or TPM2/Secure-Boot auto-unlock).**
  Rejected by Daniel's explicit "no at-rest encryption" call: the usability/lockout cost
  (especially for meglaptop) outweighs protecting a machine that holds no sensitive data. This
  reverses an earlier draft of this ADR; the no-encryption decision is the one of record.
- **ext4 root / ZFS.** btrfs subvolumes chosen to mirror the prior layout and stay light on
  8 GB; ZFS is overkill here.
- **Boot a NixOS USB / install locally on the Surface.** Viable fallbacks if no dongle; the
  dongle + nixos-anywhere from NixMain is the chosen path.
