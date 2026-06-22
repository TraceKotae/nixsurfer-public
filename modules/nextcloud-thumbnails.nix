# modules/nextcloud-thumbnails.nix — GNOME thumbnails for the on-demand Nextcloud mount, WITHOUT
# downloading files.
#
# GNOME thumbnails a folder by reading each file → on the rclone mount that downloads it. We avoid
# that with two pieces (mechanism validated end-to-end on nixsurfer):
#   • nixsurfer-nc-thumbnailer: GNOME's thumbnailer, sandboxed (no net, input bind-mounted to a
#     /tmp path). It can't see the original path, but statfs() still reports the backing fs — FUSE
#     for our rclone mount. FUSE ⇒ write a "loading" placeholder WITHOUT reading the file (no
#     download); local ⇒ delegate to the stock thumbnailer. Installed into ~/.local/share/
#     thumbnailers, which gnome-desktop scans FIRST (and it is first-match-wins), so ours beats
#     gdk-pixbuf/ffmpegthumbnailer for the mount.
#   • nextcloud-thumbs: a user service that watches the freedesktop thumbnail cache and, for each
#     placeholder whose Thumb::URI is under the mount, fetches Nextcloud's server preview (by
#     fileId, a few KB) and overwrites it with the real thumbnail.
# Nautilus image-thumbnails are forced to "always" so it displays cached thumbnails for the
# (remote) mount; the two pieces above ensure that never causes a download. The real thumbnail
# shows on the folder's next redraw/revisit.
{ config, lib, pkgs, ... }:

let
  cfg = config.nixsurfer.nextcloud;
  tcfg = cfg.thumbnails;

  mimeTypes = lib.concatStrings (map (m: m + ";") [
    "image/jpeg" "image/png" "image/gif" "image/bmp" "image/webp" "image/tiff"
    "image/heif" "image/heic" "image/x-xbitmap"
    "video/mp4" "video/quicktime" "video/x-matroska" "video/webm"
    "video/x-msvideo" "video/mpeg" "video/3gpp" "video/x-flv"
  ]);

  # "loading from the cloud" placeholder, rasterised at the freedesktop thumbnail sizes.
  placeholder = pkgs.runCommand "nc-loading-placeholder" {
    nativeBuildInputs = [ pkgs.librsvg ];
  } ''
    mkdir -p "$out"
    for s in 128 256 512 1024; do
      rsvg-convert -w "$s" -h "$s" ${./nc-loading.svg} -o "$out/$s.png"
    done
  '';

  flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];

  # The thumbnailer (stdlib only); stock-thumbnailer + placeholder paths baked via the wrapper.
  nc-thumbnailer = let
    py = pkgs.writers.writePython3Bin "nixsurfer-nc-thumbnailer" { inherit flakeIgnore; }
      (builtins.readFile ./nextcloud-thumbnailer.py);
  in pkgs.symlinkJoin {
    name = "nixsurfer-nc-thumbnailer";
    paths = [ py ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      wrapProgram $out/bin/nixsurfer-nc-thumbnailer \
        --set NC_PLACEHOLDER_DIR ${placeholder} \
        --set NC_GDKPIXBUF ${pkgs.gdk-pixbuf}/bin/gdk-pixbuf-thumbnailer \
        --set NC_FFMPEGTHUMB ${pkgs.ffmpegthumbnailer}/bin/ffmpegthumbnailer
    '';
  };

  # The populator (Pillow library; inotifywait on PATH).
  nc-thumbs = let
    py = pkgs.writers.writePython3Bin "nixsurfer-nc-thumbs" {
      inherit flakeIgnore;
      libraries = [ pkgs.python3Packages.pillow ];
    } (builtins.readFile ./nextcloud-thumbs.py);
  in pkgs.symlinkJoin {
    name = "nixsurfer-nc-thumbs";
    paths = [ py ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      wrapProgram $out/bin/nixsurfer-nc-thumbs \
        --prefix PATH : ${lib.makeBinPath [ pkgs.inotify-tools ]}
    '';
  };

  # .thumbnailer registration — symlinked into ~/.local/share/thumbnailers by the service so it
  # loads before (and thus overrides) the system thumbnailers for the mount's MIME types.
  thumbnailerEntry = pkgs.writeText "nixsurfer-nextcloud.thumbnailer" ''
    [Thumbnailer Entry]
    TryExec=${nc-thumbnailer}/bin/nixsurfer-nc-thumbnailer
    Exec=${nc-thumbnailer}/bin/nixsurfer-nc-thumbnailer %i %o %s
    MimeType=${mimeTypes}
  '';

  installEntry = pkgs.writeShellApplication {
    name = "nixsurfer-nc-thumbnailer-install";
    runtimeInputs = [ pkgs.coreutils ];
    text = ''
      d="$HOME/.local/share/thumbnailers"
      mkdir -p "$d"
      ln -sfn ${thumbnailerEntry} "$d/nixsurfer-nextcloud.thumbnailer"
    '';
  };

in {
  options.nixsurfer.nextcloud.thumbnails.enable = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Show GNOME thumbnails for the on-demand Nextcloud mount from server-rendered previews,
      without downloading files. Requires nixsurfer.nextcloud.enable. Picking up the thumbnailer
      registration needs a Nautilus restart / re-login.
    '';
  };

  config = lib.mkIf (cfg.enable && tcfg.enable) {
    environment.systemPackages = [ nc-thumbnailer nc-thumbs ];

    systemd.user.services.nextcloud-thumbs = {
      description = "Populate GNOME thumbnails from Nextcloud server previews (no file download)";
      after = [ "nextcloud-mount.service" ];
      wants = [ "nextcloud-mount.service" ];
      partOf = [ "graphical-session.target" ];
      wantedBy = [ "graphical-session.target" ];
      unitConfig.ConditionUser = cfg.user;
      path = [ pkgs.inotify-tools ];
      serviceConfig = {
        ExecStartPre = "${installEntry}/bin/nixsurfer-nc-thumbnailer-install";
        ExecStart = lib.concatStringsSep " " [
          "${nc-thumbs}/bin/nixsurfer-nc-thumbs"
          "--server ${cfg.serverUrl}"
          "--user ${cfg.username}"
          "--password-file ${cfg.passwordFile}"
          "--mount %h/${cfg.mountName}"
          "--cache %h/.cache/thumbnails"
        ];
        Restart = "on-failure";
        RestartSec = "5s";
      };
    };

    # Nautilus must be on "always" to display thumbnails for the (remote) mount; the thumbnailer +
    # populator ensure that never means a file download. Merges with the other dconf dbs.
    programs.dconf.profiles.user.databases = [
      { settings."org/gnome/nautilus/preferences".show-image-thumbnails = "always"; }
    ];
  };
}
