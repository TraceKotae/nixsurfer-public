# nixsurfer

> **About this copy.** This is a curated, read-only copy of the private repository that configures
> nixsurfer, my laptop and second admin station, a device on my self-hosted estate's mesh: its
> configuration and its history, cut from `main` on 2026-12-04. Every commit but the one on top, this
> preface, is one of the private repo's, rewritten: its date, author and message are its own, save what
> was taken out of every commit or replaced in it. Taken out: two handover notes an agent wrote for the
> sessions of other repositories; two of this repo's decision records, with their rows in the ADR
> index, which leaves gaps in its numbering; and the session link that closed some messages. Replaced:
> my name, by my first name, wherever it appears; my email address, by GitHub's no-reply address in the
> author and committer lines and by a stand-in in the files; the names of a family member's laptops,
> the MAC address a printer is named after, and the name of one private project's notes vault, by
> stand-ins; and in messages, the ids of this repo's own commits, by the copy's. Some passages are also
> shortened. Other commit ids, in the files and in messages, name commits of other repositories or of
> the private one, and do not resolve here; nor do this repo's pull request numbers (`#NN`), though an
> `#NN` after an ADR or a task names one of its decisions or sessions. Where a co-author line names
> Claude, that is the AI assistant I build the estate with (Claude Code). It is here to be read.
>
> The estate it belongs to is public as [TraceKotae/manamesh](https://github.com/TraceKotae/manamesh):
> a task named after manamesh is one on its board, which that copy leaves out but for two goals, and an
> ADR is one of this repo's own unless it is written with another repository's name — manamesh's, or
> that of zaneyos, the configuration of my desktop, NixMain, which some files here are copies of —
> though a few lines leave that to their context. Some lines below have aged, among them the links a
> reader would follow: the family laptop's repository, linked as `meglaptop` here, is private, archived
> when that laptop was retired on 2026-10-24; `TraceKotae/nixsurfer` is the private repository this
> copy is cut from; and `fleet-logs`, `nextcloud-ondemand` and zaneyos (`TracesZaneyOS`) are private,
> `nextcloud-ondemand`'s code vendored here under `vendor/nextcloud-ondemand/`.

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
| `modules/boot-orchestrator.nix`, `.py` | The login: NixMain's orchestrator over this machine's steps — unlock, update, vault entries, trash reap (ADR-0029). |
| `modules/update-engine.nix` | The login-triggered update engine (ADR-0003/0004/0007), and the trash-reap step. |
| `modules/credential-store.nix` | The LUKS2 credential store a YubiKey touch opens after login, and `nixsurfer-unlock` (ADR-0022). |
| `modules/flatpak.nix` | The one Flathub app (the Bambu slicer) and the wiring that keeps Flathub out of activations (ADR-0024). |
| `modules/obsidian-vault.nix` | Obsidian in vault sessions, as on NixMain: the Nextcloud desktop client, `vault-sync`, the session unit (ADR-0028). |
| `modules/obsidian-vault.py`, `modules/nc-repo-sync.py` | **Copies of NixMain's** (zaneyos `modules/home/`): a fix in one may be needed in the other — change both (ADR-0028). |
| `modules/slots.nix`, `modules/slots.py` | `slots NAME`: a Claude session in every checkout of a repo, a kitty tab each; `slots.py` is **NixMain's file byte for byte** (zaneyos `modules/home/cli/`): change both, `cmp` them first (ADR-0030). |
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
token; `nixsurfer-unlock` is the login's first step: with a key plugged in it asks, and opens all
of them with one touch. The store closes when the machine reboots. Its recovery key lives only in manamesh
(`secrets/nixsurfer-store.yaml`); losing both YubiKeys is that repo's break-glass problem.
Since ADR-0028 KWallet lives there too, so a Brave started before the touch cannot read its
cookie key — as on NixMain — and an Element started before it cannot read the key to its Matrix
login (it offers to clear its data: answer No, the default). Start both after the unlock.

## Obsidian vaults (ADR-0028)

Type `vault` in the launcher: each vault has an entry ("Vault · Daily"). A pick syncs that vault
(the touch first, if the store is closed), opens it in Obsidian, and when Obsidian closes lists the
vault's own changes — y, Enter or 10 s commits and pushes them, n sets them aside in git stash. It is
NixMain's setup: Nextcloud's desktop client keeps the vaults' files — one connection, the account's
root to `~/NCRepoSync`, so a vault is `~/NCRepoSync/repositories/<bucket>/<vault>` — and each vault
has a `.git` of its own that never syncs. `nc-repo-sync.py` and `obsidian-vault.py` are **copies of NixMain's** — a fix in
one may be needed in the other; `diff` them before changing either (each says how at its top).

What the connection brings is chosen in the client's window: a new folder on the server arrives by
itself unless it is unticked, and the client asks first only above 500 MB. A new vault needs nothing
by hand: after the next unlock or pick it gets its `.git` (`nc-repo-sync --attach`, once the client
is idle) and its entry. Folders without a marker naming an origin — the code repos — stay plain files.
The store stays open across a logout, so only the first unlock after a boot restarts KWallet's daemons.

Once for the machine, **before the first switch to ADR-0028**, with the store open and Brave (and
anything else that uses the wallet) closed — KWallet moves into the store:

```sh
pkill -x .kwalletd6-wrapped; pkill -x .ksecretd-wrapped
sudo install -d -o daniel -g users -m 0700 /var/lib/nixsurfer-store/kwalletd
cp -a ~/.local/share/kwalletd/* /var/lib/nixsurfer-store/kwalletd/   # the files: `/.` would copy the folder's 0755 too
diff -r ~/.local/share/kwalletd /var/lib/nixsurfer-store/kwalletd && rm ~/.local/share/kwalletd/*
sudo chown root:root ~/.local/share/kwalletd && sudo chmod 0755 ~/.local/share/kwalletd
sudo chattr +i ~/.local/share/kwalletd
```

Then switch, log out and in, and give the wallet an empty password in KWallet Manager — the store
protects it now (Daniel, 2026-10-29). Then the client's first login (its window) — **not** its default
local folder `~/Nextcloud`, which is the on-demand mount — with the account's root to `~/NCRepoSync`.

## Claude sessions in slots (ADR-0030)

`slots manamesh`, from any terminal: one kitty window with a tab per checkout of manamesh —
`manamesh`, `manamesh-2`, … in `~/Projects/repos/{forge,gitlab,github}` (`gitlab/NAME` when two hold
the name) — and each tab keeps `claude --remote-control --effort max` running in its checkout. It is NixMain's slots (zaneyos ADR 0018), its `slots.py` the same file:

- **The store first.** With the credential store closed, `slots NAME` asks for the touch: the forge
  and git's token for it are in the store. No key, or the touch refused: no window opens.
- **A fresh session** starts on main at `origin/main`, the checkout put there only when nothing would
  be lost; a checkout holding work gets a session whose first turn reports it and waits for your word.
- **The conversation comes back.** Only a clean exit (`/exit`, Ctrl+C twice) ends it: after a closed
  window, a reboot or a power cut, `slots NAME` resumes each tab's conversation. `/exit`
  brings a fresh session 5 s later (Enter: now, p: pause, q: close the slot).
- `slots NAME --status` shows each checkout's tab, session, branch and what it would bring back; every
  step is a line in `~/.local/state/slots/log`. A new slot: clone the repo beside the others as `NAME-N`.

## How updates work (day-2)

There is **no unattended daemon**. At every login a fullscreen terminal opens the **boot
orchestrator** — NixMain's contract over this machine's steps (ADR-0029; NixMain's is zaneyos ADR
0001). After a 3 s settle it runs **unlock** (the credential store: with a YubiKey plugged in it asks
first; with none it is skipped), **update**, **vault entries** and **reap trash**, which needs the
store and is skipped without it. Each step is a program of its own, and its exit code says ok,
flagged, skipped or failed. The window keeps only what needs you: it closes by itself after a clean
login and otherwise waits for Enter. Every run is a line in
`~/.local/state/boot-orchestrator/runs.jsonl`.

The update step, `nixsurfer-update`:

1. waits for the network (≤1 min),
2. `git pull`s this repo (read-only key) into `/var/lib/nixsurfer/repo` — and, on the same
   connection, the branches Renovate parks its updates on,
3. does a **cheap** check — compares the pulled commit to the running
   `system.configurationRevision` (no `nix eval` before you consent) — and shows what is
   **waiting upstream**: updates that are open on a branch and not on `main`,
4. if there's a new commit, asks **"Install now? [Y/n]"**,
5. on yes, works out what the install would cost (`plan`). Pre-built: it goes ahead. **Not
   pre-built**: it names what would be built on the tablet and asks msa2 to build it. Without a
   kernel among them it waits the few minutes that takes and then installs; with one, the update
   is offered again at the next login. Building here anyway stays one keypress away,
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
tablet, it summons the builder and, unless a kernel is involved, waits up to five minutes for it. If the
update still is not pre-built it installs nothing and exits **3**; `--build-locally` builds here on
purpose. The login never passes `-y`. Its other exit codes are the orchestrator's, by hand too: **0**
nothing outstanding · **10** something to look at (waiting upstream, a staged kernel, an update not
yet pre-built) · **11** declined · **12** could not check (offline) · **1** failed.

**Package updates** (nixpkgs, security) ride the same path: a weekly **Renovate** GitHub Action bumps
`flake.lock`, opens a PR and merges it once its check is green (ADR-0015), and the next login offers
whatever is on `main` like any other commit. Green means the system *evaluates* — every package it
would build is worked out, none is built — since #99 merged green over a package nixpkgs had removed
(brave, 2026-11-06) and every install after it failed on the tablet. The update step shows a freshness line — `packages N days old …` — which goes loud past two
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

**Who merges** (ADR-0015, Revision 2026-10-05). **Renovate does, on a green `flake check`** — the lock
bump first, then the claude-code pin, one branch per run, so both are normally on `main` by Friday
evening. It did not for nine days (2026-09-26 to 10-05): a merge at an unpredictable hour meant an
uncached login, and an uncached login meant a kernel compile on the tablet. The engine now asks before
it builds (ADR-0025), so that reason is gone. A NixOS release migration and a claude-code major are
still opened and left for a hand. Whatever fails its check stays open — and shows in the login
terminal's *waiting upstream* box, which is the only place such a wait was ever going to be noticed.
msa2 as the merger (manamesh `docs/tasks/nixsurfer-build-gates-merge.md`) would still be the stronger
gate — nothing on `main` that has not been built — but it is no longer what an update waits for.

**Who builds** (ADR-0020, ADR-0025). The estate cache (manamesh ADR-0060) is what turns a Surface-kernel
week from ~3 h of compiling on the tablet into a signed download. But msa2 builds **when it is
summoned, not when `main` moves** — GitHub cannot reach the mesh-only topic that summons it — so a
commit that lands here is *not* pre-built until someone asks:

```sh
curl -d go https://ntfy.manamesh.org/manamesh-builders   # any mesh peer; msa2 builds the tip of main
```

The engine asks for you. Renovate's Friday merge lands after msa2's one clock, so the first login
after it finds the cache cold *every week* — the claude-code pin alone is a real build. So when an
install is not pre-built the engine says so *before* building and summons the builder; unless a kernel
is among the builds it then waits the minute or two msa2 needs and installs in the same login. A kernel
week is offered again at the next login (or run `nixsurfer-update` once msa2 is done). Either way the
worst case is a delay, not a kernel compile. Off-mesh there is nobody to ask and the only question is
whether to build here — the cache accelerates the device and is never a dependency.

**Flatpak apps** (today just the Bambu slicer — **ADR-0024**) are declared in `modules/flatpak.nix` but
delivered by Flathub: `main` decides *which* apps exist, Flathub decides their version. The reconcile
deliberately never runs inside an activation — an unreachable Flathub would otherwise look like a failed
activation and roll a good system update back — so a boot timer installs what the repo declares, and the
engine reconciles and updates after every apply, a live switch and a staged kernel alike (ADR-0025),
where a failure can only be a log line. What moved is printed and ledgered as `flatpaks-updated`.

Rollback: a failed *activation* self-heals to the previous generation; a kernel that won't
boot falls back to the systemd-boot generation menu (boot-counting auto-revert is deferred —
ADR-0012). Generations older than 30 days are collected weekly (`nix-gc.timer`); the boot menu
keeps the last 10.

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

The setup key enrolls the peer once, at the first unlock; delete `/etc/nixsurfer/netbird-setup-key`
afterwards. Without it the NetBird login unit is skipped, not failed.

## Hardware

Surface Pro 7+ · i5-1135G7 (Tiger Lake) · 8 GB RAM (zram, no disk swap) · single 128 GB NVMe
(`HFM128GDGTNG-87A0A`) · Wi-Fi (AX201) + USB-C Ethernet for setup · Intel Iris Xe (`i915`) ·
UEFI + systemd-boot · Secure Boot setup-mode · TPM2 present · **unencrypted** (no at-rest
encryption — ADR-0010).
