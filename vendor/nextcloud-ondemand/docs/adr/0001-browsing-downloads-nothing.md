# 1. Browsing an on-demand mount downloads nothing: four layers, one source

- Status: Proposed
- Date: 2026-10-10
- Deciders: Daniel

## Context

Three machines (nixmain, nixsurfer, meglaptop) mount Nextcloud accounts on demand with `rclone mount`
and show thumbnails in Dolphin from the server's rendered previews, through a small KIO plugin. Each
machine carried its own copy of that plugin and its module; the copies had drifted.

Two things were wrong. Opening a folder could start a download of a file nobody had opened, and
thumbnails sometimes did not appear. The explanation on record (nixsurfer ADR-0019) blamed a KDE
thumbnail plugin for reading archives, and the remedy was the plugin allowlist. That explanation does
not hold: `comicbookthumbnail` declares only the comic-book types, and the reads happen with the
allowlist in place.

What was measured, with Dolphin run headless under strace against throwaway and real mounts (KIO
6.26.0, kio-extras 26.04.3, Dolphin 26.04.3, Qt 6.11.2, rclone 1.75.1, Nextcloud 35.0.1):

- **Qt reads a file to learn its type whenever the file's name does not name exactly one type**
  (`qmimedatabase.cpp`: zero matches, or more than one at any weight, then `peek(16384)`). Read on
  listing: `.png` (shared-mime-info gives `*.png` to image/png and, at lower weight, to image/apng),
  `.7z.002` and later parts, `.exe`, `.iso`, `.opus`, `.json`, anything without a known extension.
  Never read: `.zip`, `.rar`, `.7z`, `.7z.001`, `.tgz`, `.jpg`, `.mp4`, `.pdf`.
- **Two places ask, and neither is behind the allowlist.** KIO's stat for each preview job
  (`filepreviewjob.cpp` asks for the type, `file_unix.cpp` reads to find it), for files in the folder
  on screen. And the folder-preview code (`kio-extras thumbnail.cpp`), which works out the type of up
  to 500 files inside every visible subfolder before it checks whether a plugin may run. Showing a
  folder that holds six subfolders and no files opened 184 files.
- **rclone turns the 16 KiB read into megabytes.** On the wire, one such read of a 161 MB file
  brought 17.5 MB with rclone's defaults; rclone itself counts 13 MB of that.
- **The progress dialog made it look worse than it was.** It showed for any transfer of a file of
  16 MB or more, however little had moved, and called every transfer "Downloading", uploads too.
  The only `.zip` in the mounts' cache and journal had been uploaded through the mount, and the
  dialog had called that a download.
- **KIO gives a thumbnail five seconds** and then kills the job; the old plugin waited sixty. Under
  load the worker was killed, its helper processes were left running, and files were asked for again.
- **Folder previews never contained images** (measured on nixmain; the laptops run the same code).
  The worker picks the first installed plugin for a type, finds KDE's own image plugin disabled, and
  gives up; it never reaches ours.

## Decision

One repo holds the plugin, its helper, the progress watcher and a NixOS module; the three machines
use it and keep only what is their own (accounts, paths, which desktop).

The repo is private. A machine's config repo cannot fetch a second private repo while it builds: the
laptops' update engines pull with a deploy key, which GitHub binds to one repository (tried on
nixsurfer: "Repository not found"), and their CI, Renovate and the estate's builder are each scoped to
one repository too. So each config repo carries a copy under `vendor/nextcloud-ondemand/`, pinned by
commit and by the hash of the directory, written by `update-vendored`. The hash is checked whenever
the config repo is evaluated, so a copy edited in place stops the build: changes are made here only.

Browsing downloads nothing because of four layers, each closing a different door:

1. **A read is cheap.** `--buffer-size 0 --vfs-read-chunk-size 256k`: the same 16 KiB read now brings
   259 KiB. This is the only layer that covers every program, not just KDE.
2. **The mount is a slow path to KDE.** Each mount is listed in `~/.config/network_mounts`. KDE then
   builds no folder previews there and decides types by name. Folders on a mount show plain icons.
3. **`*.png` names one type.** A MIME override leaves image/apng with `*.apng` only.
4. **The allowlist stays.** Without it KDE's own plugins read whole images, videos, e-books and office
   files; that part of the old reasoning was right.

The plugin asks the server once per thumbnail, by path, and is done or killed inside four seconds;
its helper cannot outlive the worker; a failure says why in the worker's log. The progress dialog
shows once 4 MB have moved, and names the direction.

`nc-ondemand-selftest` asks the running pieces whether all of this holds: rclone for its options, KDE
for how it sees the mount and which plugins may run, Qt for whether it would read a PNG, the server
for one thumbnail. `--touched N` lists what the mounts pulled in the last N minutes.

With layers 2 to 4 in place on the real mount, a folder of 179 screenshots opened no file at all and
got 179 thumbnails, 0.25 to 0.37 s each.

## Consequences

- A file in the folder on screen whose name names no type, or several, still gets one 16 KiB read:
  layer 1 makes that 259 KiB instead of 17.5 MB. Programs other than KDE's get layer 1 only.
- Opening a file is slightly slower, because its first requests are small: a 5 MB photo took 1.95 s
  instead of 1.75 s, a 9.4 MB one 3.5 s instead of 3.0 s, over a link that carries 3.6 MB/s.
- Two settings are used for something other than their stated purpose. Declaring a FUSE mount in a
  list meant for NFS and SMB is the one switch KDE offers for "do not look inside"; it also makes KDE
  skip other content-based work there (metadata extraction, folder previews). The MIME override
  applies to the whole session: a file named `.png` is image/png by name everywhere. Content
  detection still recognises an animated PNG.
- The list in `~/.config/network_mounts` is replaced at every login. Paths added there by hand in
  System Settings do not survive.
- Session variables and the config link take effect at the next login.
- A change here reaches a machine when its copy is brought up to date: one command and a pull request
  in that machine's repo. Nothing moves on a machine because this repo moved.
- Files the server cannot preview (animated WebP, among others) cost one request of about 0.2 s on
  every visit and show a generic icon.

## Alternatives considered

- **A flake input.** Needs a credential for this repo wherever a config repo is built: a key on each
  laptop and a change to its update engine, a secret on the estate's builder, token steps in CI and
  Renovate. It also makes a bare-metal reinstall need a GitHub login.
- **`git subtree`.** Its pulls find the previous import through commits that a squash merge removes,
  and the config repos are squash-merged.

- **Patch KIO and kio-extras** so they never read content on these paths. Airtight, but every KDE
  bump then rebuilds KDE on the laptops. Rejected for that reason before, and again.
- **Remove KDE's folder-preview plugin from the allowlist.** Stops the subfolder reads but not the
  reads in the folder on screen, and takes folder previews away from local folders too.
- **`--buffer-size 0` alone.** rclone then reports 64 KiB per read, but 4.2 MB still arrive: the
  server keeps answering a 128 MiB range request until the connection is dropped.
- **Remember files the server has no preview for.** The server answers 404 both for "no preview" and
  for "not uploaded yet", so a photo copied into the mount would keep its missing thumbnail.
- **Cap how many previews are asked for at once.** Not needed to make this work; it trades thumbnail
  speed for server load and belongs with a decision about the server's worker pool.
