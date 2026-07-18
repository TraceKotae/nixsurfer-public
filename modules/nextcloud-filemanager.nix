# modules/nextcloud-filemanager.nix — Dolphin as the fleet file manager, with a custom KIO thumbnail
# plugin so the on-demand Nextcloud mounts get real thumbnails from server previews WITHOUT downloading.
#
# Why a custom plugin (ADR-0014, supersedes ADR-0013's PCManFM-Qt stack): the accounts are mounted on
# demand (rclone VFS, modules/nextcloud-mount.nix), so READING a file = downloading it. Dolphin
# thumbnails via KIO plugins, and KIO's built-ins (imagethumbnail / jpegthumbnail / ffmpegthumbs) all
# read the file. They can't be out-prioritised by registration (they claim explicit MIME types; ties
# break on non-deterministic plugin load order on Nix). So we ship our own KIO::ThumbnailCreator
# (kio-nextcloud-thumbnail/) for the image+video types AND disable the file-reading built-ins *for
# Dolphin* via /etc/xdg/dolphinrc's [PreviewSettings] Plugins= list — a plugin absent from that list
# never runs, so ours wins deterministically.
#
# The plugin is a thin shim: it execs the wrapped Python thumbnailer (`thumbnailer` below,
# modules/nextcloud-thumbnailer.py) — that script resolves the Nextcloud fileId and fetches the server
# preview on the mount (no read), and delegates to gdk-pixbuf/ffmpegthumbnailer off the mount. It is
# multi-account: the wrapper bakes NC_ACCOUNTS_FILE (a JSON table of all mounts → server/user/pwfile) and
# the script picks the right account by which mount a path is under. (The mounts: nextcloud-mount.nix.)
{ config, lib, pkgs, ... }:

let
  cfg = config.nixsurfer.nextcloud;
  tcfg = cfg.thumbnails;
  accounts = import ./nextcloud-accounts.nix { inherit lib cfg; };

  flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];

  # The preview-plugin allowlist, written into BOTH KDE config layers below (see the comment there for
  # why two). One definition so the layers can never drift apart and disagree about what may read a file.
  previewPlugins = "nixsurferncthumbnail,directorythumbnail";

  # The account routing table the (single, shared) thumbnailer reads: a JSON file passed by store path —
  # no shell/env escaping, and it exposes only mount/server/user/pwfile-PATH (passwords stay in their files).
  ncAccountsJson = pkgs.writeText "nc-accounts.json" (builtins.toJSON
    (map (a: { mount = a.mountPath; server = cfg.serverUrl; user = a.username; pwfile = a.passwordFile; }) accounts));

  # The thumbnailer (Pillow for downscale; the account table + delegate paths baked via the wrapper). It
  # is the no-download engine; the KIO plugin below just execs it with the freedesktop `%i %o %s` argv.
  thumbnailer = let
    py = pkgs.writers.writePython3Bin "nixsurfer-nc-thumbnailer" {
      inherit flakeIgnore;
      libraries = [ pkgs.python3Packages.pillow ];
    } (builtins.readFile ./nextcloud-thumbnailer.py);
  in pkgs.symlinkJoin {
    name = "nixsurfer-nc-thumbnailer";
    paths = [ py ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      wrapProgram $out/bin/nixsurfer-nc-thumbnailer \
        --set NC_ACCOUNTS_FILE ${ncAccountsJson} \
        --set NC_GDKPIXBUF ${pkgs.gdk-pixbuf}/bin/gdk-pixbuf-thumbnailer \
        --set NC_FFMPEGTHUMB ${pkgs.ffmpegthumbnailer}/bin/ffmpegthumbnailer
    '';
  };

  # The KIO::ThumbnailCreator plugin (kio-nextcloud-thumbnail/), built with kdePackages.callPackage so it
  # links the SAME KF6/Qt6 as the Plasma session (ABI match, or the plugin silently won't load). The
  # wrapped thumbnailer's store path is baked into the C++ at build time. The built .so lands in
  # $out/lib/qt-6/plugins/kf6/thumbcreator/, which Plasma's qt integration puts on QT_PLUGIN_PATH, so
  # listing it in systemPackages is enough for discovery. The same derivation is the flake's CI check
  # (built there with a placeholder path to compile-test each nixpkgs bump — ADR-0015).
  ncKioThumbnail = pkgs.kdePackages.callPackage ../kio-nextcloud-thumbnail/package.nix {
    thumbnailerPath = "${thumbnailer}/bin/nixsurfer-nc-thumbnailer";
  };

in {
  options.nixsurfer.nextcloud.thumbnails.enable = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Show thumbnails for the on-demand Nextcloud mounts in the file manager from server-rendered
      previews, without downloading files (Dolphin + a custom KIO::ThumbnailCreator plugin that reuses
      the server-preview thumbnailer; /etc/xdg/dolphinrc disables the file-reading built-ins). Requires
      nixsurfer.nextcloud.enable. Picking up the plugin + the file-manager switch needs a log out / log in.
    '';
  };

  config = lib.mkIf (cfg.enable && tcfg.enable) {
    # Dolphin is the file manager; our KIO plugin + dolphinrc give it no-download mount thumbnails.
    # Okular is the native (touch-friendly) PDF viewer, set as the application/pdf handler below.
    environment.systemPackages = [
      thumbnailer
      ncKioThumbnail
      pkgs.kdePackages.dolphin
      pkgs.kdePackages.okular
    ];

    # Deterministic thumbnail priority (the crux — see ADR-0014). KIO picks one plugin per MIME type from
    # the ENABLED list only; a disabled plugin never runs. So we enable OUR plugin and OMIT every
    # file-READING built-in (imagethumbnail/jpegthumbnail/ffmpegthumbs, and the document/ebook/audio/svg
    # readers). Result: on the mounts, only images + videos get thumbnails — from server previews, never a
    # download. directorythumbnail stays: it builds folder previews by asking KIO to thumbnail contained
    # entries, which routes images/videos back through our (no-download) plugin.
    #
    # Folder previews are the sharp edge here: the worker builds one by THUMBNAILING THE FILES INSIDE the
    # folder (kio-extras thumbnail.cpp, thumbForDirectory → createSubThumbnail). createSubThumbnail does
    # gate on the enabled list, so a .zip is skipped — but only if the list actually reached the worker.
    #
    # TWO files, because KIO resolves that list PER APPLICATION, and the apps do NOT agree:
    #   • Dolphin — reads its own dolphinrc, forwards it to the worker as `enabledPlugins` metadata
    #     (KIO filepreviewjob.cpp). Covered by dolphinrc.
    #   • The KDE file dialog (KFilePreviewGenerator) — reads `dolphinrc` too, explicitly, whatever app
    #     it is embedded in. Also covered by dolphinrc.
    #   • A caller that passes no list — KIO::PreviewJob falls back to `[PreviewSettings] Plugins` in ITS
    #     OWN rc, with kdeglobals underneath. Covered only once kdeglobals carries the allowlist.
    #   • The worker itself, when reached without that metadata (a direct thumbnail:/ request rather than
    #     via PreviewJob) — falls back to KIO::PreviewJob::defaultPlugins() = every installed thumbnailer
    #     bar textthumbnail, which INCLUDES comicbookthumbnail (application/zip + x-tar/x-gzip/x-rar/
    #     x-7z-compressed; it reads the archive to render a cover). Also covered only via kdeglobals.
    # Hence the allowlist goes in kdeglobals as well — the layer every KConfig lookup falls through to.
    # On a --vfs-cache-mode full mount an open-for-read pulls the WHOLE object, so one stray archive
    # thumbnail is a whole-file download.
    #
    # NOT covered by either file: an app that hands PreviewJob its own explicit plugin list, since that
    # bypasses KConfig entirely. Gwenview does exactly this — `KIO::PreviewJob::availablePlugins()`, i.e.
    # EVERY installed thumbnailer (gwenview thumbnailprovider.cpp). Config cannot reach it; the only
    # controls are which plugins exist on disk, or not shipping the app. See ADR-0019.
    #
    # `[$i]` marks the key IMMUTABLE (KDE kiosk): a user-level ~/.config/<app>rc can no longer override
    # it. Without that, ticking a box in Dolphin's Previews settings silently rewrites the list into the
    # user's rc and the no-download guarantee is gone with no visible trace. Both files carry the same
    # `previewPlugins` value, so it cannot matter which layer wins.
    #
    # AIRTIGHT — do NOT add the doc/archive/audio thumbnailers here. The list cannot be scoped to a path
    # (KIO has no per-path control) and Nextcloud only previews images/videos, so enabling e.g. the PDF or
    # comicbook readers would DOWNLOAD those types when browsed on a mount. Local off-mount docs show
    # generic icons; that's the price of the no-download guarantee (lesson first learned on nixmain).
    environment.etc."xdg/dolphinrc".text = ''
      [PreviewSettings]
      Plugins[$i]=${previewPlugins}
    '';

    # The same allowlist for every non-Dolphin KDE app (kdeglobals is KConfig's shared fallback layer).
    environment.etc."xdg/kdeglobals".text = ''
      [PreviewSettings]
      Plugins[$i]=${previewPlugins}
    '';

    # Open folders in Dolphin and PDFs in Okular (was Brave under GNOME — Okular is native and better on
    # touch). The update engine's terminal is kitty, not a file manager, so nothing depends on a
    # particular FM here.
    xdg.mime.defaultApplications = {
      "inode/directory" = "org.kde.dolphin.desktop";
      "application/pdf" = "org.kde.okular.desktop";
    };
  };
}
