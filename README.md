# nixsurfer

NixOS configuration for **nixsurfer** — a Microsoft Surface Pro 7+ (Intel Core i5-1135G7,
Tiger Lake), migrated from Arch Linux via
[`nixos-anywhere`](https://github.com/nix-community/nixos-anywhere) and kept up to date by a
small **login-triggered, consented GitOps engine**.

It is the proof-of-concept for a fleet of "laptops for unexperienced users on weak hardware,
maintained by an admin via GitOps — admins keep full control, maintenance is as simple as
possible." Proven: mum's [`meglaptop`](https://github.com/TraceKotae/meglaptop) was seeded
from this pattern and is live since 2026-07-11 — nixsurfer no longer doubles as its
template, and the two repos may diverge (standalone per ADR-0002). The **decisions live in
[`docs/adr/`](docs/adr/)** (start at the [index](docs/adr/README.md)); this README is the
operational summary.

Since 2026-09-20 it is **also Daniel's second admin station** — the Linux seat for estate
work while NixMain is booted into Windows. That promotion changes two of this repo's
premises and is recorded in
[ADR-0022](docs/adr/0022-admin-station-credentials-behind-one-touch.md).

Flake host: `nixosConfigurations.nixsurfer` — NixOS 26.05, `x86_64-linux`.

## Files

| File | Purpose |
|------|---------|
| `flake.nix` | Inputs (nixpkgs 26.05, nixos-hardware, disko, nix-flatpak) + the `nixsurfer` host; stamps `system.configurationRevision`. |
| `configuration.nix` | systemd-boot, KDE Plasma 6/Wayland, German keyboard, NetworkManager, **hardened** users/SSH, NetBird, zram. |
| `hardware-configuration.nix` | Kernel modules, Intel microcode, platform (hand-authored from a live audit). |
| `disko.nix` | Disk layout — wipes the NVMe and creates the ESP + btrfs subvolumes (no encryption). |
| `modules/update-engine.nix` | The only bespoke code: the login-triggered update engine (ADR-0003/0004/0007). |
| `modules/credential-store.nix` | The LUKS2 credential store a YubiKey touch opens after login, and `nixsurfer-unlock` (ADR-0022). |
| `modules/flatpak.nix` | The one Flathub app (the Bambu slicer) and the wiring that keeps Flathub out of activations (ADR-0024). |
| `keys/nixmain.pub` | NixMain's SSH key, trusted for admin/recovery. |

Surface kernel/firmware/quirks come from `nixos-hardware`'s `microsoft-surface-pro-intel`.
Disk: single 128 GB NVMe → 1 GiB FAT32 ESP (`/boot`) + btrfs subvolumes `@`→`/`, `@home`→`/home`,
`@nix`→`/nix`, `@log`→`/var/log` (zstd). No swap partition (zram). **No at-rest encryption** —
deliberate (ADR-0010): service-consumer laptops with no persistent data, where a boot
passphrase is a usability/lockout burden.
That call stands; its reason no longer does. An admin station holds credentials worth
protecting (ADR-0022), so the disk stays unencrypted and the things that open the estate —
`~/.ssh`, glab's and gh's tokens, the mesh identity and the Nextcloud app passwords — move into a
LUKS2 file that one YubiKey touch opens after login, bind-mounted in place over the paths
programs already use — and nothing on the disk opens a box or a secret without it
(`modules/credential-store.nix`). No key plugged in means no mesh, no `~/.ssh` and no forge
token; `nixsurfer-unlock` runs first in the login terminal and opens all of them with one
touch. The store closes when the machine reboots. Its recovery key lives only in manamesh
(`secrets/nixsurfer-store.yaml`); losing both YubiKeys is that repo's break-glass problem.

## How updates work (day-2)

There is **no unattended daemon**. At every login a terminal opens and runs
`nixsurfer-login`:

1. waits for the network (≤5 min),
2. `git pull`s this repo (read-only key) into `/var/lib/nixsurfer/repo` — and, on the same
   connection, the branches Renovate parks its updates on,
3. does a **cheap** check — compares the pulled commit to the running
   `system.configurationRevision` (no `nix eval` before you consent) — and shows what is
   **waiting upstream**: updates that are open on a branch and not on `main`,
4. if there's a new commit, asks **"Install now? [Y/n]"**,
5. on yes, works out what the install would cost (`plan`). Pre-built: it goes ahead. **Not
   pre-built**: it names what would be built on the tablet and offers to ask msa2 to build it
   and install at the next login (the default), or to build here anyway,
6. builds once, then activates the built result directly (`switch`, or `boot`+reboot when the
   kernel or its module tree changed — a new initrd alone is not a reboot), self-rolling-back a
   failed activation — then updates the Flatpaks,
7. writes the outcome (and an up-to-date heartbeat) to the separate **`fleet-logs`** repo. No
   run ends without a line there: one that is cut off is recorded as `interrupted`.

Steps 3 and 5 are **ADR-0025**: an update crosses four stages on its way here — opened, merged,
built, installed — and until 2026-10-05 this screen could see only the second. It said
"already up to date" over a bump that had been open for a day.

The admin's whole control surface is *"what's on `main`."* Push a commit → it's offered at the
next login. Privilege is one passwordless wrapper (`sudo nixsurfer-update check|apply`); the
on-device config key is **read-only** (a stolen laptop can't alter anyone's config — the
guardrail), and only a separate, write-scoped key can append to `fleet-logs`.

**By hand**, `nixsurfer-update` runs the same flow in any terminal. `nixsurfer-update -y` gives the
consent on the command line instead of at the prompt, so it needs no terminal at all — an SSH
session, or an agent that reads its output — and grants nothing new. It installs but never reboots: a staged kernel is reported and the reboot
stays a person's. It installs a **pre-built** update only: if installing would mean building on the
tablet, it summons the builder, installs nothing and exits **3** — re-run it a few minutes later, or
pass `--build-locally` to build here on purpose. The login terminal never passes `-y`.

**Package updates** (nixpkgs, security) ride the same path: a weekly **Renovate** GitHub Action bumps
`flake.lock` and opens a PR (ADR-0015), and the next login offers whatever is on `main` like any other
commit. The login terminal shows a freshness line — `packages N days old …` — which goes loud past two
missed weeks instead of promising a cadence it cannot observe. The same producer keeps `claude-code`
pinned ahead of nixpkgs: a custom manager bumps the version marker in `configuration.nix`, a post-upgrade
task rewrites its digest, and `flake check` builds the pin before the PR can merge. Renovate's window is
the **whole of Friday** (Berlin), because GitHub delivers a scheduled run hours late and a narrow window
silently swallowed four weeks of updates — **ADR-0015 §Revision** carries the measurements. Renovate's
hourly PR cap is off (`prHourlyLimit: 0`) and the lock bump goes first: Renovate works through it last,
and the cap once let two other PRs hold it back without a word. Per-input nix digest bumps are off, so
nothing but the weekly bump moves `flake.lock`, and a NixOS release migration stays a hand-merge however
Renovate classifies it. An out-of-band bump is the `renovate` workflow dispatched with
**`ignore-schedule`**.

**Who merges** (ADR-0015 §Revision). Renovate opens the bump and does not merge it: what reaches this
machine should have been built first, and a full build of the closure is a stronger gate than `flake
check`, which only evaluates the config and builds `checks.*`. **Today the merge is a hand** on a green
PR — and the login terminal's *waiting upstream* box is where that wait shows (ADR-0025). msa2 becoming
the merger — watch the branch, build it, merge it on green and leave it alone on failure — is the next
step and lives in manamesh (`docs/tasks/nixsurfer-build-gates-merge.md`). There is deliberately **no
automatic deadline**: msa2 is to be the only merger, so a build that fails stays unmerged, and an msa2
outage delays a bump instead of landing it unbuilt.

**Who builds** (ADR-0020, ADR-0025). The estate cache (manamesh ADR-0060) is what turns a Surface-kernel
week from ~3 h of compiling on the tablet into a signed download. But msa2 builds **when it is
summoned, not when `main` moves** — GitHub cannot reach the mesh-only topic that summons it — so a
commit that lands here is *not* pre-built until someone asks:

```sh
curl -d go https://ntfy.manamesh.org/manamesh-builders   # any mesh peer; msa2 builds the tip of main
```

The engine asks for you. When an install is not pre-built it says so *before* building, offers to
summon the builder and come back at the next login, and `nixsurfer-update -y` does exactly that. A
hand-merge followed by a login is therefore safe: the worst case is one login of delay, not a kernel
compile. Off-mesh there is nobody to ask and the only question is whether to build here — the cache
accelerates the device and is never a dependency.

**Flatpak apps** (today just the Bambu slicer — **ADR-0024**) are declared in `modules/flatpak.nix` but
delivered by Flathub: `main` decides *which* apps exist, Flathub decides their version. The reconcile
deliberately never runs inside an activation — an unreachable Flathub would otherwise look like a failed
activation and roll a good system update back — so a boot timer installs what the repo declares, and the
engine reconciles and updates after every apply, a live switch and a staged kernel alike (ADR-0025),
where a failure can only be a log line. What moved is printed and ledgered as `flatpaks-updated`.

Rollback: a failed *activation* self-heals to the previous generation; a kernel that won't
boot falls back to the systemd-boot generation menu (boot-counting auto-revert is deferred —
ADR-0012).

## Install (from NixMain, which has nixos-anywhere)

> **This wipes the Surface's only disk.** nixsurfer holds no persistent data (ADR-0010), so
> the wipe is intended; it still needs an explicit go.

> **Since ADR-0022, :22 answers on the mesh only** — so this no longer reaches a *running*
> nixsurfer over the LAN. It still works against an installer ISO or live USB, whose own
> sshd is open; a reinstall of the running machine goes over the mesh (after a touch) or
> from a live USB with the disk in hand.

Driven over a USB-C Ethernet dongle on the LAN (Wi-Fi-only would drop mid-copy). First stage
the **install-time inputs** into `./extra-files/` (git-ignored; never committed — ADR-0006):

```sh
mkdir -p extra-files/etc/nixsurfer

# Scoped deploy keys (private halves) + the login password hash + a fresh NetBird setup key.
# (Public halves are registered on GitHub: deploy-key read-only on nixsurfer,
#  logs-key read/write on fleet-logs. The hash comes from `mkpasswd -m sha-512`.)
install -m600 deploy-key extra-files/etc/nixsurfer/deploy-key
install -m600 logs-key   extra-files/etc/nixsurfer/logs-key
printf '%s' "$DANIEL_PW_HASH"    > extra-files/etc/nixsurfer/daniel-pw        && chmod 600 extra-files/etc/nixsurfer/daniel-pw
printf '%s' "$NETBIRD_SETUP_KEY" > extra-files/etc/nixsurfer/netbird-setup-key && chmod 600 extra-files/etc/nixsurfer/netbird-setup-key
```

Then run (no disk-encryption keys — the disk is unencrypted):

```sh
nixos-anywhere --flake .#nixsurfer --extra-files ./extra-files root@<TARGET_IP>
```

Do **not** pass `--generate-hardware-config`: `hardware-configuration.nix` is hand-authored and
filesystems are owned by `disko.nix`.

## Hardware

Surface Pro 7+ · i5-1135G7 (Tiger Lake) · 8 GB RAM (zram, no disk swap) · single 128 GB NVMe
(`HFM128GDGTNG-87A0A`) · Wi-Fi (AX201) + USB-C Ethernet for setup · Intel Iris Xe (`i915`) ·
UEFI + systemd-boot · Secure Boot setup-mode · TPM2 present · **unencrypted** (no at-rest
encryption — ADR-0010).
