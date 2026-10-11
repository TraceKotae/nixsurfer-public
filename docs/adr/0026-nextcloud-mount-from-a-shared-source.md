# 26. The Nextcloud mount and its thumbnails come from a shared source — and what really keeps browsing from downloading

- Status: Accepted — validated on NixMain, nixsurfer and meglaptop 2026-10-11
- Date: 2026-10-10
- Deciders: Daniel
- Amends: ADR-0002 (one component is now shared between the machines), ADR-0014 (how the no-download
  guarantee is met; folder previews), ADR-0015 (where the compile-tested plugin lives), ADR-0019 (its
  account of what read the archives)

## Context

Opening a folder on the mount could start a transfer of a file nobody had opened, and thumbnails
sometimes stayed away. Both were investigated on NixMain with Dolphin run headless under strace
against throwaway and real mounts, on the versions this machine runs too (KIO 6.26.0, kio-extras
26.04.3, Dolphin 26.04.3, Qt 6.11.2, rclone 1.75.1). The measurements are in the shared repo's own
ADR-0001 (`vendor/nextcloud-ondemand/docs/adr/`); what they change here:

- **ADR-0019's account of the 2025 archive reads is wrong.** `comicbookthumbnail` declares the seven
  comic-book types only, and no installed plugin claims `application/zip`. What read the split
  archive's parts was type detection: Qt opens a file and reads 16 KiB whenever its name does not name
  exactly one type, and KDE asks for the type of files in the folder on screen and of up to 500 files
  inside every visible subfolder — before any plugin list is consulted. `.7z.002` names no type;
  `.7z.001` does, which is why part 1 alone was never touched. `.png` names two.
- **rclone made each of those reads expensive**: 17.5 MB over the wire for one 16 KiB read.
- **The progress dialog overstated it**: it showed for any transfer of a big file, however little had
  moved, and called uploads downloads.
- **ADR-0014 assumed folder previews route images back through our plugin.** They never did: the
  worker picks the first installed plugin for a type, finds KDE's own disabled, and gives up.
- The plugin waited sixty seconds on its helper; KIO gives a thumbnail five and then kills the worker.
- This machine, meglaptop and NixMain each carried a copy of the module and plugin. They had drifted:
  meglaptop alone had the login-name fix, NixMain an older plugin.

## Decision

**Take the mount, the plugin, its helper and the progress dialog from the `nextcloud-ondemand` repo.**
This repo keeps what is the machine's own: the account (`configuration.nix`), Dolphin and Okular as
handlers, and the kdeglobals layer of the allowlist (`modules/nextcloud-filemanager.nix`).

**The source is carried as a pinned copy**, `vendor/nextcloud-ondemand/`, not fetched as a flake input.
The repo is private, and nothing that builds this machine can open a second private repo: the engine
pulls with a deploy key (ADR-0006), which GitHub binds to one repository — tried on the device, the
answer is "Repository not found" — and CI, Renovate and the estate's builder are scoped the same way.
`vendor/nextcloud-ondemand.nix` records the commit and the hash of the directory; evaluation stops
when the directory no longer matches, so the copy cannot be changed here. It is brought up to date
with `vendor/nextcloud-ondemand/update-vendored` on a station that can read the repo, and arrives as
an ordinary pull request. Everything is built from this repo's own nixpkgs.

Browsing downloads nothing because of four layers, of which the allowlist is one:

1. a read is cheap (`--buffer-size 0 --vfs-read-chunk-size 256k`: 259 KiB instead of 17.5 MB);
2. the mount is declared a slow path to KDE (`~/.config/network_mounts`), so it builds no folder
   previews there and decides types by name;
3. `*.png` names one type (a MIME override);
4. the allowlist, unchanged in substance: ADR-0019's **decision stands** — both config layers,
   immutable — because without it KDE's own plugins read whole images, videos and documents.

Folders on the mount show plain folder icons. `nc-ondemand-selftest` asks rclone, KDE, Qt and the
server whether the four hold; `--touched N` lists what the mount pulled in the last N minutes.

## Consequences

- ADR-0002 deferred a "shared-core flake" until duplication hurt. It did, for this one component.
  Everything else stays per machine, and nothing of one machine's configuration or secrets is shared.
  The repo stays self-contained: no new credential on the device, in CI or on the builder.
- A change in the shared source reaches this machine only when its copy is updated here, by a pull
  request. The weekly lock bump (ADR-0015) still compiles the plugin against the new KF6 and runs
  the helper's tests, now from the copy.
- Renovate leaves `vendor/` alone (`config:recommended` ignores it), so the copy's own `flake.lock`
  and workflow file are never bumped here.
- A file in the folder on screen whose name names no type or several still gets one read, now 259 KiB.
  Programs other than KDE's benefit from layer 1 only. Gwenview remains out of reach, as in ADR-0019.
- Opening a file is slightly slower (first requests are small): a 5 MB photo 1.95 s instead of 1.75 s.
- `~/.config/network_mounts` is replaced at every login; a path added by hand does not survive.
- Run `nc-ondemand-selftest` after a KDE or Qt bump: a regression here is silent.

## Alternatives considered

- **Keep three copies in step by hand.** That is what drifted. The pinned copy differs in the one
  way that matters: it cannot be edited in place.
- **A flake input.** A key on each laptop and a change to its update engine, a secret on the estate's
  builder, token steps in CI and Renovate; and a reinstall would need a GitHub login.
- **Patch KIO and kio-extras** to never read content on the mount. Airtight, but rebuilds KDE on the
  device at every bump — rejected in ADR-0014 and ADR-0019, and again.
- **Drop `directorythumbnail` from the allowlist.** Stops the subfolder reads, not the reads in the
  folder on screen, and takes folder previews from local folders too.
