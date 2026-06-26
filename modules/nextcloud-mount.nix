# modules/nextcloud-mount.nix — on-demand Nextcloud for the fleet (rclone VFS).
#
# The fleet's laptops have tiny disks (nixsurfer 128 GB, meglaptop 64 GB) but their owners'
# Nextcloud accounts run to hundreds of GB / terabytes. Full sync is impossible and selective
# sync needs a human to babysit what's synced, so we mount the account ON DEMAND with rclone:
# the whole tree is browsable, files download only when opened, and a size-capped LRU VFS cache
# evicts what hasn't been touched — nobody ever manages disk space. (Handover for the server
# side: docs/handover-manamesh-thumbnails.md.)
#
# Two user-session pieces (run as cfg.user, scoped via ConditionUser so the gdm/root user
# managers skip them):
#   • nextcloud-mount     — rclone mount of the WebDAV remote, --vfs-cache-mode full, capped.
#   • nextcloud-progress  — watches rclone --rc and shows a zenity dialog for big (>= thresholdMB)
#                           on-demand downloads, so opening a video isn't a silent spinner
#                           (modules/nextcloud-progress.py).
#
# Thumbnails (Dolphin shows server-rendered previews via a custom KIO plugin, no file download)
# live in modules/nextcloud-filemanager.nix.
{ config, lib, pkgs, ... }:

let
  cfg = config.nixsurfer.nextcloud;

  davUrl = "${cfg.serverUrl}/remote.php/dav/files/${cfg.username}/";

  # ExecStartPre: verify the secret, ensure the mountpoint, and render rclone.conf into the
  # unit's RuntimeDirectory (tmpfs, 0700) with the app-password obscured into rclone's format.
  mountPrep = pkgs.writeShellApplication {
    name = "nextcloud-mount-prep";
    runtimeInputs = with pkgs; [ rclone coreutils ];
    text = ''
      pwfile="${cfg.passwordFile}"
      if [ ! -r "$pwfile" ]; then
        echo "nextcloud-mount: app-password file $pwfile is missing or unreadable" >&2
        echo "  stage it (mode 600, owned by ${cfg.user}) — see ADR-0006." >&2
        exit 1
      fi
      mkdir -p "$HOME/${cfg.mountName}"
      umask 077
      # shellcheck disable=SC2154  # RUNTIME_DIRECTORY is provided by systemd (RuntimeDirectory=)
      conf="$RUNTIME_DIRECTORY/rclone.conf"
      pass="$(rclone obscure "$(cat "$pwfile")")"
      {
        echo "[nextcloud]"
        echo "type = webdav"
        echo "url = ${davUrl}"
        echo "vendor = nextcloud"
        echo "user = ${cfg.username}"
        echo "pass = $pass"
      } > "$conf"
    '';
  };

  # The progress-dialog watcher (Python, stdlib only); zenity comes from the unit's PATH.
  nextcloud-progress = pkgs.writers.writePython3Bin "nextcloud-progress" {
    flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];
  } (builtins.readFile ./nextcloud-progress.py);

in {
  options.nixsurfer.nextcloud = {
    enable = lib.mkEnableOption "the on-demand Nextcloud mount (rclone VFS) for the fleet user";

    user = lib.mkOption {
      type = lib.types.str; default = "daniel";
      description = "Local user whose graphical session runs the mount + progress dialog.";
    };
    username = lib.mkOption {
      type = lib.types.str; default = "daniel";
      description = "Nextcloud account name (WebDAV path + auth).";
    };
    serverUrl = lib.mkOption {
      type = lib.types.str; default = "https://nextcloud.manamesh.org";
      description = "Nextcloud base URL (no trailing slash).";
    };
    mountName = lib.mkOption {
      type = lib.types.str; default = "Nextcloud";
      description = "Folder under the user's home where the account is mounted.";
    };
    passwordFile = lib.mkOption {
      type = lib.types.str; default = "/etc/nixsurfer/nextcloud-app-pw";
      description = ''
        App-password file (NOT the account password), staged out-of-band (ADR-0006), mode 600
        owned by cfg.user. Mint one in Nextcloud → Security → Devices & sessions.
      '';
    };
    cacheMaxSize = lib.mkOption {
      type = lib.types.str; default = "15G";
      description = ''
        Soft cap on the local VFS cache: a background cleaner evicts least-recently-used IDLE files
        to stay under it. It only caps idle files — an OPEN file can't be evicted, so opening a
        file bigger than this (or bigger than free disk) blows past the cap. The real disk backstop
        is cacheMinFreeSpace.
      '';
    };
    cacheMinFreeSpace = lib.mkOption {
      type = lib.types.str; default = "5G";
      description = ''
        Keep at least this much FREE on the disk — rclone evicts idle cached files to stay above
        it, so the cache can't fill the disk in normal use. A single file bigger than the free
        space still can't be fully cached: its read fails (ENOSPC) rather than bricking the disk.
      '';
    };
    cacheMaxAge = lib.mkOption {
      type = lib.types.str; default = "720h";
      description = "Evict cached files untouched this long (generous; the size cap is the real limiter).";
    };
    dirCacheTime = lib.mkOption {
      type = lib.types.str; default = "5m";
      description = "Directory-listing cache time — the window a server-side change takes to appear (WebDAV has no push).";
    };
    rcAddr = lib.mkOption {
      type = lib.types.str; default = "127.0.0.1:5572";
      description = "Localhost address for rclone's remote-control API (read by the progress watcher).";
    };
    thresholdMB = lib.mkOption {
      type = lib.types.int; default = 16;
      description = "Show the progress dialog only for downloads at/above this size.";
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = with pkgs; [ rclone fuse3 zenity ];

    # /etc/nixsurfer holds the fleet's staged secrets, created 0700 root at install for the
    # root-only keys (deploy-key etc.). The mount runs as cfg.user (a USER service) and must
    # TRAVERSE this dir to read its own 0600 app-password, so widen it to 0711 (traverse, not
    # list) — the root-owned keys keep their 0600 mode and stay unreadable. Re-asserted on every
    # activation (self-healing, and correct on a fresh meglaptop where the dir predates its keys).
    systemd.tmpfiles.rules = [ "d /etc/nixsurfer 0711 root root - -" ];

    systemd.user.services.nextcloud-mount = {
      description = "On-demand Nextcloud mount (rclone VFS)";
      wantedBy = [ "default.target" ];
      unitConfig.ConditionUser = cfg.user;   # only the fleet user — skip gdm/root user managers
      serviceConfig = {
        Type = "simple";   # rclone stays in the foreground; the progress watcher self-retries the rc API
        RuntimeDirectory = "nextcloud-mount";   # /run/user/UID/nextcloud-mount (tmpfs)
        RuntimeDirectoryMode = "0700";
        # /run/wrappers/bin first for the setuid fusermount3 (unprivileged FUSE mount).
        Environment = [ "PATH=/run/wrappers/bin:/run/current-system/sw/bin" ];
        ExecStartPre = "${mountPrep}/bin/nextcloud-mount-prep";
        ExecStart = lib.concatStringsSep " " [
          "${pkgs.rclone}/bin/rclone mount nextcloud: %h/${cfg.mountName}"
          "--config %t/nextcloud-mount/rclone.conf"
          "--vfs-cache-mode full"
          "--vfs-cache-max-size ${cfg.cacheMaxSize}"
          "--vfs-cache-min-free-space ${cfg.cacheMinFreeSpace}"
          "--vfs-cache-max-age ${cfg.cacheMaxAge}"
          "--vfs-cache-poll-interval 1m"
          "--dir-cache-time ${cfg.dirCacheTime}"
          "--rc --rc-addr ${cfg.rcAddr} --rc-no-auth"
          "--umask 077"
          "--log-level INFO"
        ];
        ExecStop = "-${pkgs.fuse3}/bin/fusermount3 -uz %h/${cfg.mountName}";
        Restart = "on-failure";
        RestartSec = "10s";
      };
    };

    systemd.user.services.nextcloud-progress = {
      description = "Progress dialog for large Nextcloud on-demand downloads";
      after = [ "nextcloud-mount.service" ];
      wants = [ "nextcloud-mount.service" ];
      partOf = [ "graphical-session.target" ];
      wantedBy = [ "graphical-session.target" ];
      unitConfig.ConditionUser = cfg.user;
      path = [ pkgs.zenity ];
      serviceConfig = {
        ExecStart = "${nextcloud-progress}/bin/nextcloud-progress --rc-addr ${cfg.rcAddr} --threshold-mb ${toString cfg.thresholdMB}";
        Restart = "on-failure";
        RestartSec = "5s";
      };
    };
  };
}
