# 19. Preview allowlist in kdeglobals too, and immutable

- Status: Accepted — 2026-07-18
- Date: 2026-07-18
- Deciders: Daniel
- Extends ADR-0014 (does not supersede it: the mechanism is the same allowlist, applied one layer wider)

## Context

ADR-0014 rests the whole no-download guarantee on one file: `/etc/xdg/dolphinrc`'s
`[PreviewSettings] Plugins=` allowlist. Chasing a reported archive download through the live sources
(KIO 6.26.0, kio-extras 26.04.3, Dolphin 26.04.3) showed that this foundation is narrower than ADR-0014
assumed, and that its failure mode is silent and total.

The mechanism, precisely:

- **A folder preview is built by thumbnailing the files INSIDE the folder** — kio-extras
  `thumbnail.cpp`, `thumbForDirectory()` iterates the directory and calls `createSubThumbnail()` per
  entry. So the *types a folder contains* matter even if nobody ever opens them.
- `createSubThumbnail()` does gate on the enabled list (`thumbnail.cpp:781`), and Dolphin does forward
  its list to the worker as `enabledPlugins` metadata (KIO `filepreviewjob.cpp:596`). The gate is real.
- But the list is resolved **per application**, and **the fallback when the key is absent is
  `KIO::PreviewJob::defaultPlugins()` = every installed thumbnailer except `textthumbnail`** — Dolphin
  `kfileitemmodelrolesupdater.cpp:98`, and the thumbnail worker itself at `thumbnail.cpp:259`. That set
  includes `comicbookthumbnail`, which claims `application/zip`, `application/x-7z-compressed`,
  `application/x-tar`, `application/x-gzip`, `application/x-rar` and **reads the archive** to find a
  cover image. On a `--vfs-cache-mode full` mount, that read is a download.

So the guarantee is not "the allowlist restricts the thumbnailers". It is "**the allowlist is present**".
Absent, or overridden by a user-level rc, and every file-reading thumbnailer is enabled at once.

This is not theoretical. nixmain's rclone VFS cache still holds
sixteen 512 MB multi-part 7z volumes, head-read on
**2025-12-28 22:56–23:01** while a folder thumbnail was drawn (sparse: ~4–13 MB actually pulled per
part, ~64 MB total). nixmain's `dolphinrc` did not gain the allowlist until **2026-06-30**; before that
Dolphin had no key to read and fell straight through to `defaultPlugins()`. nixsurfer itself was never
exposed *via Dolphin* — `/etc/xdg/dolphinrc` has carried the list since ADR-0014 (2026-06-26) — but it
was one missing or overridden key away from the same outcome, with nothing to make the loss visible.

## Decision

- **Write the allowlist to `/etc/xdg/kdeglobals` as well as `/etc/xdg/dolphinrc`**, both rendered from a
  single `previewPlugins` definition in `modules/nextcloud-filemanager.nix` so the two layers cannot
  drift apart. kdeglobals is the layer every KConfig lookup falls through to, so it also covers the
  thumbnail worker's own fallback (a direct `thumbnail:/` request that arrives without `enabledPlugins`
  metadata) and any preview consumer that reads its own rc rather than Dolphin's.
- **Mark the key immutable** — `Plugins[$i]=`, the KDE kiosk marker. A user-level `~/.config/<app>rc`
  can no longer override it. This is the realistic regression path: Dolphin's Previews settings page
  writes exactly that file, so ticking one box there would otherwise silently and permanently re-enable
  the file-reading thumbnailers.

Verified off-device before deploying, with `kreadconfig6` against the rendered files: unset → empty (the
`defaultPlugins()` path); kdeglobals set → allowlist for an app with no own entry; a user rc overrides a
*mutable* system key; `[$i]` beats that override. Whole-system eval passes, so no `environment.etc`
collision — no NixOS module writes `/etc/xdg/kdeglobals`.

## Consequences

- The guarantee no longer depends on one file being present *and* unedited. Both the "key missing" and
  the "user re-enabled it" paths are closed.
- **Off-mount documents, archives and ebooks now show generic icons in every KDE app**, not just
  Dolphin. Same trade ADR-0014 already accepted, applied wider.
- The Previews checkboxes in Dolphin's settings are greyed out. That is the point of `[$i]`, but it is
  user-visible and will look like a bug to anyone who does not know why.
- **Known limitation, accepted, not fixed:** an app that hands `PreviewJob` its own explicit plugin list
  bypasses KConfig entirely and cannot be reached by either file. **Gwenview does exactly this** —
  `KIO::PreviewJob::availablePlugins()`, i.e. every installed thumbnailer (`thumbnailprovider.cpp`) — and
  separately reads raster images directly off the mount to thumbnail them, because a FUSE path satisfies
  `isLocalFile()`. Browsing a mount folder in Gwenview therefore still downloads, archives and photos
  alike. Dolphin is the supported file manager on the fleet; this is documented rather than fixed
  because the only real remedies are dropping the package or trimming kio-extras (see Alternatives).

## Alternatives considered

- **Drop `directorythumbnail`.** Kills folder previews entirely, which removes the enumerate-the-contents
  behaviour that exposes archives. Rejected: it discards a genuinely useful feature to work around a
  problem the allowlist already solves when present, and it would not have helped in the observed case —
  with the key absent, `defaultPlugins()` enables the archive readers for directly-browsed files too.
- **Trim the file-reading thumbcreator plugins out of `kio-extras`** (overlay + `rm` in `postInstall`).
  The genuinely airtight fix: a plugin that does not exist on disk cannot be selected by *any* app,
  config-driven or not, so it would close Gwenview's PreviewJob path as well. Rejected for now on cost —
  it forces a local `kio-extras` rebuild on weak hardware, recurring on every Renovate flake bump
  (ADR-0015), and it still would not stop Gwenview reading raster images directly. Revisit if the
  Gwenview exception starts to bite.
- **Drop Gwenview** (`environment.plasma6.excludePackages`). Closes both Gwenview paths for free, but
  costs the fleet its image viewer on a photo-centric tablet. Deferred; ADR-0014 deliberately kept it.
- **Leave the key mutable.** Simpler, and honest about the user owning their settings. Rejected: the
  regression is invisible — thumbnails keep appearing, they just start costing downloads.
- **Patch KIO/Dolphin so the fallback is empty rather than "everything".** The correct upstream fix, and
  arguably a bug worth reporting: a missing config key should not silently enable every file reader on a
  machine whose whole design forbids reading files. Rejected here as fleet policy — patching KDE
  survives upgrades badly, which ADR-0014 already rejected for the same reason.
