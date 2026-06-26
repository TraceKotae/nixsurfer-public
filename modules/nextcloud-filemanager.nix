# modules/nextcloud-filemanager.nix — Dolphin as the fleet file manager, with a custom KIO
# thumbnail plugin so the on-demand Nextcloud mount gets real thumbnails from server previews
# WITHOUT downloading files.
#
# Why a custom plugin (ADR-0014, supersedes ADR-0013's PCManFM-Qt stack): the Nextcloud account is
# mounted on demand (rclone VFS, modules/nextcloud-mount.nix), so READING a file = downloading it.
# Dolphin thumbnails via KIO plugins, and KIO's built-ins (imagethumbnail / jpegthumbnail /
# ffmpegthumbs) all read the file. They can't be out-prioritised by registration (they claim
# explicit MIME types; ties break on non-deterministic plugin load order on Nix). So we ship our own
# KIO::ThumbnailCreator (kio-nextcloud-thumbnail/) for the image+video types AND disable the
# file-reading built-ins *for Dolphin* via /etc/xdg/dolphinrc's [PreviewSettings] Plugins= list — a
# plugin absent from that list never runs, so ours wins deterministically.
#
# The plugin is a thin shim: it execs the SAME wrapped Python thumbnailer (`thumbnailer` below,
# modules/nextcloud-thumbnailer.py) that drove libfm-qt before — that script resolves the Nextcloud
# fileId and fetches the server preview on the mount (no read), and delegates to
# gdk-pixbuf/ffmpegthumbnailer off the mount. So all the real logic is unchanged and DE-independent;
# only the discovery/exec front-end moved from libfm-qt to KIO. (The mount: modules/nextcloud-mount.nix.)
{ config, lib, pkgs, ... }:

let
  cfg = config.nixsurfer.nextcloud;
  tcfg = cfg.thumbnails;

  mount = "/home/${cfg.user}/${cfg.mountName}";

  flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];

  # The thumbnailer (Pillow for downscale; server/auth/mount/delegate paths baked via the wrapper).
  # Reused verbatim from the previous (PCManFM-Qt) design — it is the no-download engine; the KIO
  # plugin below just execs it with the freedesktop `%i %o %s` argv.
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

  # The KIO::ThumbnailCreator plugin (kio-nextcloud-thumbnail/). Built with kdePackages.callPackage
  # so it links the SAME KF6/Qt6 as the Plasma session (ABI match, or the plugin silently won't
  # load). The wrapped thumbnailer's store path is baked into the C++ at build time. The built .so
  # lands in $out/lib/qt-6/plugins/kf6/thumbcreator/, which Plasma's qt integration puts on
  # QT_PLUGIN_PATH, so listing this package in systemPackages is enough for discovery.
  ncKioThumbnail = pkgs.kdePackages.callPackage ({ stdenv, cmake, extra-cmake-modules, kio, qtbase }:
    stdenv.mkDerivation {
      pname = "nixsurfer-nc-kio-thumbnail";
      version = "1";
      src = ../kio-nextcloud-thumbnail;
      nativeBuildInputs = [ cmake extra-cmake-modules ];
      buildInputs = [ kio qtbase ];
      dontWrapQtApps = true; # a plugin .so, no executable to wrap
      postPatch = ''
        substituteInPlace nixsurferncthumbnail.cpp \
          --replace-fail '@THUMBNAILER@' '${thumbnailer}/bin/nixsurfer-nc-thumbnailer'
      '';
    }) { };

in {
  options.nixsurfer.nextcloud.thumbnails.enable = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Show thumbnails for the on-demand Nextcloud mount in the file manager from server-rendered
      previews, without downloading files (Dolphin + a custom KIO::ThumbnailCreator plugin that
      reuses the server-preview thumbnailer; /etc/xdg/dolphinrc disables the file-reading built-ins).
      Requires nixsurfer.nextcloud.enable. Picking up the plugin + the file-manager switch needs a
      log out / log in.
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

    # Deterministic thumbnail priority (the crux — see ADR-0014). KIO picks one plugin per MIME type
    # from the ENABLED list only; a disabled plugin never runs. So we enable OUR plugin and OMIT
    # every file-READING built-in (imagethumbnail/jpegthumbnail/ffmpegthumbs, and the document/ebook/
    # audio/svg readers). Result: on the mount, only images + videos get thumbnails — from server
    # previews, never a download — exactly matching the old PCManFM-Qt behaviour. directorythumbnail
    # stays: it builds folder previews by asking KIO to thumbnail contained entries, which routes
    # images/videos back through our (no-download) plugin.
    #
    # Trade-off: the enabled list is GLOBAL (KIO has no per-path control), so local OFF-mount
    # documents/ebooks/audio show generic icons too. Acceptable on a Nextcloud thin-client tablet,
    # and it keeps the no-download guarantee airtight. To restore local doc thumbnails, add those
    # plugins here — but then those types would ALSO download when browsed on the mount.
    environment.etc."xdg/dolphinrc".text = ''
      [PreviewSettings]
      Plugins=nixsurferncthumbnail,directorythumbnail
    '';

    # Open folders in Dolphin and PDFs in Okular (was Brave under GNOME — Okular is native and better
    # on touch). The update engine's terminal is kitty, not a file manager, so nothing depends on a
    # particular FM here.
    xdg.mime.defaultApplications = {
      "inode/directory" = "org.kde.dolphin.desktop";
      "application/pdf" = "org.kde.okular.desktop";
    };
  };
}
