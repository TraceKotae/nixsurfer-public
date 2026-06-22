# modules/nextcloud-thunar.nix — Thunar + Tumbler as the fleet file manager, so the on-demand
# Nextcloud mount gets real thumbnails from server previews WITHOUT downloading files.
#
# Why not GNOME/Nautilus: GNOME runs thumbnailers in a bwrap sandbox (no network) and Nautilus
# caches the first pixbuf and won't re-read an externally-updated thumbnail without a full restart,
# so server-preview thumbnails could never be shown live. Thunar's thumbnail service (Tumbler) runs
# .thumbnailer commands UN-sandboxed (real path + network), and tumbler.rc here tells every BUILT-IN
# thumbnailer to Exclude the mount — so on the mount our thumbnailer is the ONLY one Tumbler runs,
# and no built-in ever reads (downloads) a mounted file just to thumbnail it. One script, no
# placeholder/populator/refresh. (The mount itself: modules/nextcloud-mount.nix.)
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
  # on XDG_DATA_DIRS), where Tumbler's DesktopThumbnailer plugin discovers it. writeText keeps the
  # desktop-entry free of stray indentation (a malformed entry is silently ignored by Tumbler).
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

  # The stock tumbler.rc, but with every BUILT-IN thumbnailer told to Exclude the mount: on the
  # mount they are skipped and Tumbler falls through to our DesktopThumbnailer (the .thumbnailer
  # above, Priority=0). So no file-reading thumbnailer EVER runs on the on-demand mount → it can
  # never download a file just to thumbnail it. Off the mount the built-ins work normally. Mount
  # files of a type we don't preview (PDFs/docs — out of scope) get a generic icon, never a
  # download. We list the mount BOTH as `~/<name>` (tumblerd expands ~ in the user session) and as
  # the absolute path, so a ~-expansion quirk can't silently drop the exclude (which would mean a
  # built-in runs on the mount and downloads files).
  excl = "Excludes=~/${cfg.mountName};${mount}";
  tumblerRc = ''
    # Managed by modules/nextcloud-thunar.nix. The built-in IMAGE thumbnailers Exclude the Nextcloud
    # mount so they never download a file to thumbnail it; on the mount only our DesktopThumbnailer
    # (.thumbnailer → nixsurfer-nc-thumbnailer, fetches the server preview) runs. The VIDEO built-ins
    # (Ffmpeg/Gst) are fully Disabled instead — Tumbler does NOT honor a video plugin's Excludes
    # (verified: it downloaded mount videos in full despite the exclude), so disabling them is the
    # only reliable way to stop a mount video being downloaded just to thumbnail it. Our thumbnailer
    # covers video (mount → server preview; local → delegate to ffmpegthumbnailer via NC_FFMPEGTHUMB).

    [JPEGThumbnailer]
    Disabled=false
    Priority=3
    Locations=
    ${excl}
    MaxFileSize=0

    [RawThumbnailer]
    Disabled=false
    Priority=3
    Locations=
    ${excl}
    MaxFileSize=0

    [PixbufThumbnailer]
    Disabled=false
    Priority=2
    Locations=
    ${excl}
    MaxFileSize=0

    [CoverThumbnailer]
    Disabled=true
    Priority=3
    Locations=~/movies
    ${excl}
    MaxFileSize=0

    [FfmpegThumbnailer]
    Disabled=true
    Priority=2
    Locations=
    ${excl}
    MaxFileSize=0

    [GstThumbnailer]
    Disabled=true
    Priority=1
    Locations=
    ${excl}
    MaxFileSize=0

    [FontThumbnailer]
    Disabled=false
    Priority=1
    Locations=
    ${excl}
    MaxFileSize=0

    [PopplerThumbnailer]
    Disabled=false
    Priority=1
    Locations=
    ${excl}
    MaxFileSize=0

    [OdfThumbnailer]
    Disabled=false
    Priority=1
    Locations=
    ${excl}
    MaxFileSize=0

    [EpubThumbnailer]
    Disabled=false
    Priority=1
    Locations=
    ${excl}
    MaxFileSize=0

    [DesktopThumbnailer]
    Disabled=false
    Priority=0
    Locations=
    Excludes=
    MaxFileSize=0
  '';

in {
  options.nixsurfer.nextcloud.thumbnails.enable = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Show thumbnails for the on-demand Nextcloud mount in Thunar from server-rendered previews,
      without downloading files (via Tumbler + a custom thumbnailer; tumbler.rc Excludes the mount
      from every built-in thumbnailer). Requires nixsurfer.nextcloud.enable. Picking up the
      thumbnailer + the file-manager switch needs a log out / log in.
    '';
  };

  config = lib.mkIf (cfg.enable && tcfg.enable) {
    # Thunar + its thumbnail service (Tumbler), replacing Nautilus as the file manager.
    programs.thunar.enable = true;
    services.tumbler.enable = true;
    services.gvfs.enable = true; # Thunar trash/mount/network (GNOME already enables; assert it)

    # NOTE: pkgs.ffmpegthumbnailer is deliberately NOT in systemPackages. It ships its own
    # `ffmpegthumbnailer.thumbnailer` desktop thumbnailer for video/* which Tumbler picks OVER ours
    # (tumbler.rc Excludes only restrain the built-in plugins, not external .thumbnailer files) — and
    # it reads the file, so a mount video downloads in full just to thumbnail it. Leaving it out makes
    # ours the only desktop video thumbnailer, so mount videos use the server preview (no download).
    # The binary stays in the closure via the baked NC_FFMPEGTHUMB path (local-file delegate), and
    # LOCAL video is still covered by Tumbler's own built-in FfmpegThumbnailer plugin.
    environment.systemPackages = [ thumbnailer thumbnailerEntry ];

    # One file manager for the PoC: make Thunar the default for folders and remove Nautilus. Nautilus
    # is not a direct package here — it rides in transitively via `papers` (the GNOME PDF viewer,
    # supportNautilus=true), so dropping papers is what actually removes it; PDFs open in Brave
    # instead (set as the application/pdf handler below). The update engine's terminal is
    # gnome-console, not Nautilus, so nothing here depends on Nautilus.
    environment.gnome.excludePackages = [ pkgs.nautilus pkgs.papers ];
    xdg.mime.defaultApplications = {
      "inode/directory" = "thunar.desktop";
      "application/pdf" = "brave-browser.desktop";
    };

    # /etc/xdg is first on XDG_CONFIG_DIRS, so this tumbler.rc wins over the package default.
    environment.etc."xdg/tumbler/tumbler.rc".text = tumblerRc;
  };
}
