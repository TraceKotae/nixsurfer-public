# modules/nextcloud-filemanager.nix — PCManFM-Qt as the fleet file manager, so the on-demand
# Nextcloud mount gets real thumbnails from server previews WITHOUT downloading files, AND touch
# works the way it must on a tablet (single-tap selects, DOUBLE-TAP opens, swipe scrolls).
#
# Why not GNOME/Nautilus: GNOME runs thumbnailers in a bwrap sandbox (no network), so our
# server-preview thumbnailer can't fetch previews there, and on the mount it falls back to reading
# (downloading) the file. Why not Thunar (the previous choice): GTK3 never turns a touchscreen
# double-TAP into a double-click (GDK delivers touch as touch events and never runs the
# double-press detector — verified in gdkdevice-wayland.c, and an XWayland/core-events workaround
# breaks finger-scrolling), so on the Surface you couldn't open a folder by touch at all. GTK4
# (Nautilus) handles touch per-widget and works, but see above re: thumbnails.
#
# PCManFM-Qt (Qt6) handles touch natively (Qt synthesizes the double-click; QScroller handles the
# swipe) AND its libfm-qt execs freedesktop .thumbnailer commands itself, UN-sandboxed, with the
# real path — so our thumbnailer (below) fetches the server preview and never downloads. The catch:
# libfm-qt thumbnails IMAGES with its own internal Qt reader (which would read = download the mount
# file), only delegating non-image types to external thumbnailers. So we carry a small patch
# (patches/libfm-qt-nextcloud-mount-no-download.patch, applied via the overlay below) that, for
# files under the mount, skips the internal reader and runs ONLY our thumbnailer (keeping
# file-reading thumbnailers like glycin off the mount). The patch reads the mount path from
# NIXSURFER_NC_MOUNT, set in the session below. (The mount itself: modules/nextcloud-mount.nix.)
{ config, lib, pkgs, ... }:

let
  cfg = config.nixsurfer.nextcloud;
  tcfg = cfg.thumbnails;

  mount = "/home/${cfg.user}/${cfg.mountName}";

  mimeTypes = lib.concatStrings (map (m: m + ";") [
    "image/jpeg" "image/png" "image/gif" "image/bmp" "image/webp" "image/tiff"
    "image/heif" "image/heic" "image/x-xbitmap"
    "video/mp4" "video/quicktime" "video/x-matroska" "video/webm"
    "video/x-msvideo" "video/mpeg" "video/3gpp" "video/x-flv"
  ]);

  flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];

  # The thumbnailer (Pillow for downscale; server/auth/mount/delegate paths baked via the wrapper).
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
        --set NC_MOUNT ${lib.escapeShellArg mount} \
        --set NC_SERVER ${lib.escapeShellArg cfg.serverUrl} \
        --set NC_USER ${lib.escapeShellArg cfg.username} \
        --set NC_PASSWORD_FILE ${lib.escapeShellArg cfg.passwordFile} \
        --set NC_GDKPIXBUF ${pkgs.gdk-pixbuf}/bin/gdk-pixbuf-thumbnailer \
        --set NC_FFMPEGTHUMB ${pkgs.ffmpegthumbnailer}/bin/ffmpegthumbnailer
    '';
  };

  # freedesktop .thumbnailer registration, installed system-wide into share/thumbnailers (which is
  # on XDG_DATA_DIRS), where libfm-qt's thumbnailer loader discovers it. writeText keeps the
  # desktop-entry free of stray indentation (a malformed entry is silently ignored). The basename
  # contains "nixsurfer" — the libfm-qt patch matches on that to run ONLY this thumbnailer on the
  # mount.
  thumbnailerFile = pkgs.writeText "nixsurfer-nextcloud.thumbnailer" ''
    [Thumbnailer Entry]
    TryExec=${thumbnailer}/bin/nixsurfer-nc-thumbnailer
    Exec=${thumbnailer}/bin/nixsurfer-nc-thumbnailer %i %o %s
    MimeType=${mimeTypes}
  '';
  thumbnailerEntry = pkgs.runCommand "nixsurfer-nextcloud-thumbnailer-entry" { } ''
    mkdir -p "$out/share/thumbnailers"
    cp ${thumbnailerFile} "$out/share/thumbnailers/nixsurfer-nextcloud.thumbnailer"
  '';

in {
  options.nixsurfer.nextcloud.thumbnails.enable = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Show thumbnails for the on-demand Nextcloud mount in the file manager from server-rendered
      previews, without downloading files (PCManFM-Qt + a custom thumbnailer; a libfm-qt patch
      keeps every file-reading thumbnailer off the mount). Requires nixsurfer.nextcloud.enable.
      Picking up the thumbnailer + the file-manager switch needs a log out / log in.
    '';
  };

  config = lib.mkIf (cfg.enable && tcfg.enable) {
    # Patch libfm-qt so the file manager never READS a file under the Nextcloud mount to thumbnail
    # it (that downloads it). pcmanfm-qt then automatically uses the patched libfm-qt.
    nixpkgs.overlays = [
      (final: prev: {
        lxqt = prev.lxqt.overrideScope (lfinal: lprev: {
          libfm-qt = lprev.libfm-qt.overrideAttrs (o: {
            patches = (o.patches or [ ])
              ++ [ ../patches/libfm-qt-nextcloud-mount-no-download.patch ];
          });
        });
      })
    ];

    # The file manager + our thumbnailer + its registration. (libfm-qt execs the .thumbnailer
    # itself; no Tumbler/tumblerd needed — that was a Thunar-ism.)
    environment.systemPackages = [ thumbnailer thumbnailerEntry pkgs.lxqt.pcmanfm-qt ];
    services.gvfs.enable = true; # trash/mount/network for the file manager (GNOME enables; assert it)

    # The patch reads the mount path from this env var to decide "is this file on the mount?".
    environment.sessionVariables.NIXSURFER_NC_MOUNT = mount;

    # Make a Qt app look at home in GNOME (Adwaita style + follow GNOME fonts/settings) so the file
    # manager isn't a dated Qt outlier for an unexperienced user.
    qt = {
      enable = true;
      platformTheme = "gnome";
      style = "adwaita";
    };

    # One file manager for the PoC: make PCManFM-Qt the default for folders and remove Nautilus.
    # Nautilus is not a direct package here — it rides in transitively via `papers` (the GNOME PDF
    # viewer, supportNautilus=true), so dropping papers is what actually removes it; PDFs open in
    # Brave instead (set as the application/pdf handler below). The update engine's terminal is
    # gnome-console, not Nautilus, so nothing here depends on Nautilus.
    environment.gnome.excludePackages = [ pkgs.nautilus pkgs.papers ];
    xdg.mime.defaultApplications = {
      "inode/directory" = "pcmanfm-qt.desktop";
      "application/pdf" = "brave-browser.desktop";
    };
  };
}
