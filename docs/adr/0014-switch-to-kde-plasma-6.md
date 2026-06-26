# 14. Switch to KDE Plasma 6 + Dolphin with a no-download KIO thumbnailer

- Status: Accepted — validated on-device 2026-06-26; merged to `main` (`gnome-baseline` tag kept as the revert point)
- Date: 2026-06-26
- Deciders: Daniel
- Supersedes the desktop choice in ADR-0011 (GNOME/Wayland) and the file-manager choice in ADR-0013
  (PCManFM-Qt + patched libfm-qt)

## Context

nixsurfer is the touch-first PoC tablet (template for mum's machine). ADR-0011 chose **GNOME**
specifically for touch polish (OSK, gestures, auto-rotation); ADR-0013 built **PCManFM-Qt + a patched
libfm-qt** to satisfy two hard requirements at once — **no-download thumbnails** on the on-demand
rclone Nextcloud mount (previews come from the server, never from reading/downloading the file) and
**full touch control**.

After living with that stack, Daniel wants to evaluate whether **KDE Plasma 6** is a *better* fit: it
is Windows-like (closer to what mum already knows), more touch-configurable, and **Dolphin** is a far
more capable, native file manager than PCManFM-Qt. The explicit question was "can Plasma be better —
*including* keeping no-download thumbnail generation?"

The researched answer (sourced to live KDE code): Plasma does **not** make thumbnails easier. Dolphin
thumbnails via **KIO plugins**, not freedesktop `.thumbnailer` files (KIO only falls back to
`.thumbnailer` for MIME types it has *no* plugin for). KIO's built-ins
(`imagethumbnail`/`jpegthumbnail`/`ffmpegthumbs`) **read the file** = download the mount. They cannot
be out-prioritised by registration: they claim explicit MIME types, and ties break on
non-deterministic plugin load order on Nix (separate store paths; there is no priority field). So
no-download previews in Dolphin require **our own KIO plugin** plus a way to stop the built-ins.

## Decision

- **Desktop = KDE Plasma 6 on Wayland.** Display manager stays **GDM** (not SDDM): GDM's Wayland
  greeter has a working on-screen keyboard, while SDDM's is broken on NixOS Plasma 6 — and login OSK
  is essential on a keyboard-less tablet. GDM drives a Plasma session fine.
- **File manager = Dolphin, no-download thumbnails preserved via a custom `KIO::ThumbnailCreator`
  plugin** (`kio-nextcloud-thumbnail/`). The plugin is a ~40-line C++ **shim** that execs the *same*
  proven Python thumbnailer (`modules/nextcloud-thumbnailer.py`) that drove libfm-qt — server preview
  on the mount (no read), local delegate off it. All real logic is unchanged and DE-independent.
- **Deterministic priority via `/etc/xdg/dolphinrc`:** `[PreviewSettings]
  Plugins=nixsurferncthumbnail,directorythumbnail` — enable our plugin and **omit** the file-reading
  built-ins. KIO never selects a plugin that isn't in the enabled list, so ours wins without patching
  KDE and without affecting other apps (Gwenview, the Previews KCM). On the mount, only images+videos
  get (server-preview, no-download) thumbnails — exactly the old behaviour.
- **Declarative Plasma settings via `/etc/xdg`** (no home-manager/plasma-manager): **Baloo** indexer
  off (`baloofilerc` `Indexing-Enabled=false` — the `localsearch` analog for weak hardware);
  **1 h screen lock** (`kscreenlockerrc` `[Daemon] Timeout=60`, preserving commit b944c20);
  **in-session maliit OSK** (`kwinrc` `[Wayland] InputMethod=`).
- **App trim** via `environment.plasma6.excludePackages`, mirroring the GNOME trim intent.
- **PDFs open in Okular** (native KDE viewer, better on touch; ships with Plasma) — was Brave.
- **Update engine autostart** flips `OnlyShowIn=GNOME` → `KDE`; otherwise KDE silently skips the
  entry and the login-triggered engine never fires.
- Done on branch `plasma6`; `main` stays GNOME (tag `gnome-baseline`) as the revert point. Because the
  update engine pulls `origin/main` (ADR-0003/0007), the live tablet is untouched until merged.

## Consequences

- Native, more capable file manager + a Windows-like shell, **with the no-download requirement
  intact**. The Qt→Adwaita theming hack (ADR-0013) is gone — Qt apps are native under Plasma.
- A new maintained artifact: a small KF6 C++ KIO plugin built on-device against `kdePackages` (ABI
  match), replacing the libfm-qt patch. The shim is tiny and reuses the Python thumbnailer, so the
  surface is small; revalidate if the `KIO::ThumbnailCreator` interface changes.
- **Trade-off (global enabled-list):** local off-mount documents/ebooks/audio show generic icons in
  Dolphin (KIO has no per-path control, so we can't enable their file-reading thumbnailers without
  letting them download those types on the mount). Acceptable on a Nextcloud thin-client; keeps the
  no-download guarantee airtight. Add those plugins back to the dolphinrc list to restore local
  thumbnails, accepting mount downloads for those types.
- **Open risks to validate on-device** (the very things ADR-0011 picked GNOME for): the in-session
  **maliit OSK** is the biggest (less turnkey on NixOS — GDM covers the *login* screen regardless);
  tablet **auto-rotation** reliability on Plasma 6 convertibles is mixed; niche MIME types only the
  disabled built-ins handled show generic icons (safe: no download).

## Validation (on-device, 2026-06-26)

Deployed to nixsurfer and validated in a live Plasma 6 Wayland session (GDM):

- **No-download thumbnails (the hard requirement): confirmed.** With the freedesktop cache cleared,
  browsing `~/Nextcloud/PhoneSync/Camera` generated 218 fresh thumbnails while rclone's transfer
  counter stayed at **0 bytes** (the ~2 MB photos would have shown ~450 MB had they been read). The
  KIO plugin fetches server previews; the file is never downloaded.
- **On-screen keyboard (the main risk): works** — maliit appears on text fields in-session (GDM
  covers the login screen). Verify in normal use: German layout (ä/ö/ü/ß) and auto-show in Brave/Firefox.
- **Auto-rotation: works.**
- **Confirmed:** `dolphinrc` enables only our plugin; Baloo disabled (`balooctl6`: "currently
  disabled", no process); 1 h lock; the KIO plugin is on `QT_PLUGIN_PATH`; the update autostart fires
  under `OnlyShowIn=KDE`.

## Alternatives considered

- **Keep GNOME (ADR-0011).** The status quo; rejected for this trial — the point is to evaluate
  Plasma's Windows-like touch UX and native Dolphin.
- **Keep PCManFM-Qt under Plasma.** Works unchanged (libfm-qt's thumbnail path is DE-independent) and
  is the lowest-risk option, but it isn't the native KDE file manager. Rejected in favour of Dolphin.
- **Dolphin, accept image downloads (no plugin).** Simplest, but reverses ADR-0013's hard no-download
  requirement on the on-demand mount. Rejected.
- **SDDM instead of GDM.** More "native" to Plasma, but its Wayland-greeter OSK is broken on NixOS
  Plasma 6. Rejected to keep a working login keyboard.
- **Patch KIO / globally disable `imagethumbnail`.** More fragile (survives upgrades worse) and breaks
  thumbnails for other apps; the `dolphinrc` enabled-list achieves the same per-Dolphin without
  patching.
