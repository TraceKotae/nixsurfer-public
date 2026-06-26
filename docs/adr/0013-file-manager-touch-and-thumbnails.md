# 13. File manager: PCManFM-Qt for touch + no-download thumbnails (patched libfm-qt)

- Status: Superseded by ADR-0014 (file manager is now Dolphin + a custom KIO thumbnail plugin)
- Date: 2026-06-23
- Deciders: Daniel
- Supersedes the file-manager choice in the on-demand-thumbnails work (was Thunar + Tumbler)

## Context

Two hard requirements collide on this touch-first tablet (ADR-0011):

1. **No-download thumbnails.** The Nextcloud account is mounted on demand (rclone VFS,
   modules/nextcloud-mount.nix); thumbnails must come from the server's preview endpoint, never
   from reading (downloading) the mounted file. A custom thumbnailer
   (modules/nextcloud-thumbnailer.py) fetches previews by fileId and writes freedesktop
   thumbnails; the file manager must drive it and must keep every file-*reading* thumbnailer off
   the mount.
2. **Full touch control.** Single-tap selects, **double-tap opens**, swipe scrolls — by touch
   alone, with no keyboard/mouse.

The first cut used **Thunar + Tumbler** (it delegates all thumbnailing to Tumbler, whose
`tumbler.rc` can per-path-exclude the built-ins, so only our thumbnailer runs on the mount).
That nails (1) but fails (2): **GTK3 never turns a touchscreen double-tap into a double-click.**
GDK delivers touch as `GDK_TOUCH_*` events and never runs the double-press detector
(verified in `gdkdevice-wayland.c`; `gtk-double-click-distance` is real but unused for touch).
Forcing GTK3 through XWayland **core** events (`GDK_CORE_DEVICE_EVENTS=1`) makes double-tap work
but turns finger-swipes into rubber-band selection — scrolling breaks. So on Thunar you cannot
open a folder by touch.

Empirical survey on the device (all measured against rclone's transfer counter):

| File manager | touch double-tap | swipe-scroll | thumbnails on mount |
|---|---|---|---|
| Thunar (GTK3) | ❌ never | ✅ | ✅ no download (unique: Tumbler + per-path excludes) |
| Nautilus (GTK4) | ✅ | ✅ | ❌ thumbnailer is bwrap-sandboxed (no net) → reads/downloads the file |
| Dolphin (Qt/KDE) | ❌ tap = open (KDE touch model) | ✅ | ❌ KIO reads the file; ignores the shared cache |
| **PCManFM-Qt (Qt6)** | ✅ | ✅ | ◑ videos no download; images read by libfm-qt's internal reader |

PCManFM-Qt is the only one that does touch *and* drives our thumbnailer (libfm-qt execs
`.thumbnailer` commands itself, un-sandboxed, with the real path — no Tumbler needed). Its one
gap: libfm-qt thumbnails **images** with an internal Qt reader (a mount read = a download),
delegating only non-image types to external thumbnailers. libfm-qt has no per-path/priority
control like `tumbler.rc`, and GNOME's `glycin` loaders also register file-reading `.thumbnailer`s
for images, so config alone can't route mount images to our thumbnailer.

## Decision

- **PCManFM-Qt is the fleet file manager** (modules/nextcloud-filemanager.nix), replacing Thunar.
  It handles touch natively (Qt synthesizes the double-click; QScroller scrolls).
- **Patch libfm-qt** (patches/libfm-qt-nextcloud-mount-no-download.patch, applied via a
  `nixpkgs.overlays` entry): for files under the mount, skip the internal image reader and run
  **only** our thumbnailer (matched by its `nixsurfer` id), so no file-reading thumbnailer
  (libfm-qt's own, or glycin) ever reads/downloads a mounted file. The mount path is passed via
  `NIXSURFER_NC_MOUNT`. Off the mount, behaviour is stock.
- **Drop Tumbler** (`services.tumbler` + `tumbler.rc`) — libfm-qt doesn't use it; it was a
  Thunar-ism. Keep the thumbnailer + its `.thumbnailer` registration and `services.gvfs`.
- **Theme Qt to Adwaita** (`qt.platformTheme = "gnome"; qt.style = "adwaita"`) so the Qt file
  manager isn't a dated outlier in GNOME for an unexperienced user.

Verified live: opening a 218-file camera folder (cache cleared) generated thumbnails via our
thumbnailer with **0 bytes** transferred; double-tap opens; scroll works.

## Consequences

- Both requirements met: native touch **and** no-download server-preview thumbnails (images and
  videos).
- We carry a **C++ patch** to a nixpkgs package. libfm-qt + pcmanfm-qt now build from source
  on-device (ADR-0005) on nixpkgs bumps — a moderate Qt build — and the patch must be re-validated
  when libfm-qt's `thumbnailjob.cpp` changes. A broken patch would break the file manager, so it is
  small and well-commented.
- The desktop gains the Qt6/LXQt libraries (libfm-qt, etc.); acceptable on the 128 GB disk.

## Alternatives considered

- **Thunar single-click to open.** Rejected: on touch, tapping to stop a moving list mis-fires as
  "open" — error-prone while scrolling.
- **Thunar via XWayland core events.** Rejected: makes double-tap work but kills swipe-scrolling.
- **Nautilus (GTK4) + un-sandbox patch.** Native touch and our `.thumbnailer` is discoverable, but
  GNOME runs it in `bwrap --unshare-all`; un-sandboxing means patching `gnome-desktop` and
  rebuilding it **plus the GNOME stack** that links it, on-device, every bump — and our thumbnailer
  still has to beat `gdk-pixbuf`/glycin for image MIME. Too heavy/fragile for weak hardware.
- **Cache populator (eager).** Pre-fill the freedesktop cache with server previews so any FM shows
  them. Rejected: warming previews for unviewed files reverses manamesh's deliberate *on-demand*
  preview model (ADR-0036 there), and lazy population races the FM's own cache-miss read.
- **Accept image downloads (no patch).** Robust and disk-safe (LRU cache cap), but each photo
  downloads once on first view — defeats the no-download design for the primary (photo-browsing)
  use case. Rejected by Daniel in favour of the patch.
