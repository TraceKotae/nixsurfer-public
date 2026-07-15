# modules/nextcloud-mount.nix — on-demand Nextcloud for the fleet (rclone VFS), one mount per account.
#
# The fleet's laptops have tiny disks (nixsurfer 128 GB, meglaptop 64 GB) but their owners' Nextcloud
# accounts run to hundreds of GB / terabytes. Full sync is impossible and selective sync needs a human
# to babysit what's synced, so we mount each account ON DEMAND with rclone: the whole tree is browsable,
# files download only when opened, and a size-capped LRU VFS cache evicts what hasn't been touched —
# nobody ever manages disk space. (Server side: docs/handover-manamesh-thumbnails.md.)
#
# Multi-account: `nixsurfer.nextcloud.accounts` is an attrset keyed by the home-folder name each account
# mounts at; every path/port is derived in modules/nextcloud-accounts.nix (shared with the thumbnail
# routing in nextcloud-filemanager.nix). A single-account laptop declares one entry; the design
# generalises to N (the meglaptop groundwork).
#
# Per account, two user-session pieces (run as cfg.user, scoped via ConditionUser so the gdm/root user
# managers skip them):
#   • nextcloud-mount-<name>     — rclone mount of the WebDAV remote, --vfs-cache-mode full, capped.
#   • nextcloud-progress-<name>  — watches rclone --rc and shows a zenity dialog for big (>= thresholdMB)
#                                  on-demand downloads (modules/nextcloud-progress.py).
#
# Thumbnails (Dolphin shows server-rendered previews via a custom KIO plugin, no file download) live in
# modules/nextcloud-filemanager.nix.
{ config, lib, pkgs, ... }:

let
  cfg = config.nixsurfer.nextcloud;
  accounts = import ./nextcloud-accounts.nix { inherit lib cfg; };

  # ONE generic prep, parameterised via the unit's Environment (no per-account store copies): verify the
  # secret, clear a stale FUSE endpoint left by a crash, ensure the mountpoint, and render rclone.conf
  # into the unit's RuntimeDirectory (tmpfs, 0700) with the app-password obscured into rclone's format.
  mountPrep = pkgs.writeShellScript "nextcloud-mount-prep" ''
    set -euo pipefail
    if [ ! -r "$NC_PWFILE" ]; then
      echo "nextcloud-mount: app-password $NC_PWFILE is missing or unreadable" >&2
      echo "  stage it (mode 600, owned by ${cfg.user}) — see ADR-0006." >&2
      exit 1
    fi
    umask 077
    /run/wrappers/bin/fusermount3 -uz "$HOME/$NC_MOUNTNAME" 2>/dev/null || true
    ${pkgs.coreutils}/bin/mkdir -p "$HOME/$NC_MOUNTNAME"
    conf="$RUNTIME_DIRECTORY/rclone.conf"
    pass="$(${pkgs.rclone}/bin/rclone obscure "$(${pkgs.coreutils}/bin/cat "$NC_PWFILE")")"
    {
      echo "[nextcloud]"
      echo "type = webdav"
      echo "url = $NC_DAVURL"
      echo "vendor = nextcloud"
      echo "user = $NC_USER"
      echo "pass = $pass"
    } > "$conf"
  '';

  # The progress-dialog watcher (Python, stdlib only); zenity comes from the unit's PATH.
  nextcloud-progress = pkgs.writers.writePython3Bin "nextcloud-progress" {
    flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];
  } (builtins.readFile ./nextcloud-progress.py);

  # Reap helper — purges the freedesktop .Trash-<uid> dirs KDE/gio drop at each account's mount
  # root and that rclone faithfully syncs to Nextcloud (rclone CAN'T filter mount writes — proven
  # live 2026-07-15). Purged files move to Nextcloud's OWN server-side trash ("Deleted files",
  # recoverable). Prints "<files>\t<bytes>" (totals across accounts) on STDOUT; a human log on
  # STDERR; best-effort (no set -e — a bad account can't hide the rest, and the caller always gets
  # a total). The update engine's `reap` verb runs it as root (which can read the user-owned
  # app-passwords) so the cleanup is surfaced + ledgered at each login; exposed at a stable
  # systemPackages path so the Nextcloud-agnostic engine calls it by name (ADR-0018). Values baked
  # from the account list (same auth/dav/pw the mount uses); a fresh throwaway rclone.conf per run
  # (no dependence on the mount being up yet).
  reapTrash = pkgs.writeShellScriptBin "nextcloud-reap-trash" ''
    export PATH=${lib.makeBinPath (with pkgs; [ rclone jq gnugrep coreutils ])}:$PATH
    total_files=0
    total_bytes=0
    reap_account() { # $1=davUrl  $2=authUser  $3=appPwFile  $4=label
      dav="$1"; user="$2"; pw="$3"; label="$4"
      [ -r "$pw" ] || { echo "reap: app-password for $label unreadable - skipping" >&2; return 0; }
      conf="$(mktemp /tmp/nc-reap.XXXXXX.conf)" || return 0
      chmod 600 "$conf"
      printf '[nc]\ntype = webdav\nurl = %s\nvendor = nextcloud\nuser = %s\npass = %s\n' \
        "$dav" "$user" "$(rclone obscure "$(cat "$pw")")" > "$conf"
      while IFS= read -r d; do
        [ -n "$d" ] || continue
        d="''${d%/}"
        js="$(timeout 30 rclone size "nc:$d" --config "$conf" --json 2>/dev/null || echo '{}')"
        objs="$(printf '%s' "$js" | jq -r '.count // 0' 2>/dev/null)"
        byts="$(printf '%s' "$js" | jq -r '.bytes // 0' 2>/dev/null)"
        case "$objs" in ""|*[!0-9]*) objs=0 ;; esac
        case "$byts" in ""|*[!0-9]*) byts=0 ;; esac
        if timeout 60 rclone purge "nc:$d" --config "$conf" >/dev/null 2>&1; then
          echo "reap: $label/$d - $objs file(s), $byts B -> Nextcloud Deleted files" >&2
          total_files=$((total_files + objs))
          total_bytes=$((total_bytes + byts))
        else
          echo "reap: purge failed for $label/$d - left in place" >&2
        fi
      done < <(timeout 30 rclone lsf nc: --config "$conf" --dirs-only 2>/dev/null | grep -E '^\.Trash-[0-9]+/$')
      rm -f "$conf"
    }
    ${lib.concatMapStringsSep "\n    " (a:
      "reap_account ${lib.escapeShellArg a.davUrl} ${lib.escapeShellArg a.username} ${lib.escapeShellArg a.passwordFile} ${lib.escapeShellArg a.name}"
    ) accounts}
    printf '%s\t%s\n' "$total_files" "$total_bytes"
  '';

  mountUnit = a: {
    description = "On-demand Nextcloud mount (${a.name})";
    wantedBy = [ "default.target" ];
    unitConfig.ConditionUser = cfg.user;   # only the fleet user — skip gdm/root user managers
    serviceConfig = {
      Type = "simple";   # rclone stays in the foreground; the progress watcher self-retries the rc API
      RuntimeDirectory = "nextcloud-mount-${a.name}";   # /run/user/UID/nextcloud-mount-<name> (tmpfs)
      RuntimeDirectoryMode = "0700";
      # /run/wrappers/bin first for the setuid fusermount3 (unprivileged FUSE mount).
      Environment = [
        "PATH=/run/wrappers/bin:/run/current-system/sw/bin"
        "NC_USER=${a.username}"
        "NC_DAVURL=${a.davUrl}"
        "NC_PWFILE=${a.passwordFile}"
        "NC_MOUNTNAME=${a.mountName}"
      ];
      ExecStartPre = "${mountPrep}";
      ExecStart = lib.concatStringsSep " " [
        "${pkgs.rclone}/bin/rclone mount nextcloud: %h/${a.mountName}"
        "--config %t/nextcloud-mount-${a.name}/rclone.conf"
        "--vfs-cache-mode full"
        "--vfs-cache-max-size ${cfg.cacheMaxSize}"
        "--vfs-cache-min-free-space ${cfg.cacheMinFreeSpace}"
        "--vfs-cache-max-age ${cfg.cacheMaxAge}"
        "--vfs-cache-poll-interval 1m"
        "--dir-cache-time ${cfg.dirCacheTime}"
        "--rc --rc-addr ${a.rcAddr} --rc-no-auth"
        "--umask 077"
        "--log-level INFO"
      ];
      ExecStop = "-${pkgs.fuse3}/bin/fusermount3 -uz %h/${a.mountName}";
      Restart = "on-failure";
      RestartSec = "10s";
    };
  };

  progressUnit = a: {
    description = "Progress dialog for large Nextcloud on-demand downloads (${a.name})";
    after = [ "nextcloud-mount-${a.name}.service" ];
    wants = [ "nextcloud-mount-${a.name}.service" ];
    partOf = [ "graphical-session.target" ];
    wantedBy = [ "graphical-session.target" ];
    unitConfig.ConditionUser = cfg.user;
    path = [ pkgs.zenity ];
    serviceConfig = {
      ExecStart = lib.concatStringsSep " " [
        "${nextcloud-progress}/bin/nextcloud-progress"
        "--rc-addr ${a.rcAddr}"
        "--threshold-mb ${toString cfg.thresholdMB}"
        "--title ${lib.escapeShellArg "Nextcloud (${a.name})"}"
      ];
      Restart = "on-failure";
      RestartSec = "5s";
    };
  };

in {
  options.nixsurfer.nextcloud = {
    enable = lib.mkEnableOption "the on-demand Nextcloud mounts (rclone VFS) for the fleet user";

    user = lib.mkOption {
      type = lib.types.str; default = "daniel";
      description = "Local user whose graphical session runs the mounts + progress dialogs.";
    };
    serverUrl = lib.mkOption {
      type = lib.types.str; default = "https://nextcloud.manamesh.org";
      description = "Nextcloud base URL (no trailing slash); shared by all accounts.";
    };
    accounts = lib.mkOption {
      default = { };
      description = ''
        Nextcloud accounts to mount on demand, keyed by the home-folder name they mount at
        (e.g. `accounts.Nextcloud.username = "daniel"` → ~/Nextcloud). Each entry gets its own rclone
        mount, progress watcher, and no-download thumbnail routing. A single-account laptop declares one
        entry; the module generalises to N (the meglaptop groundwork).
      '';
      type = lib.types.attrsOf (lib.types.submodule ({ name, ... }: {
        options = {
          username = lib.mkOption {
            type = lib.types.str;
            description = "Nextcloud account name (WebDAV path + auth).";
          };
          mountName = lib.mkOption {
            type = lib.types.str; default = name;
            description = "Folder under the user's home where this account mounts (defaults to the attr key).";
          };
          passwordFile = lib.mkOption {
            type = lib.types.str; default = "/etc/nixsurfer/nc-${name}-app-pw";
            description = ''
              App-password file (NOT the account password), staged out-of-band (ADR-0006), mode 600
              owned by `user`. Mint one in Nextcloud → Security → Devices & sessions.
            '';
          };
        };
      }));
    };
    cacheMaxSize = lib.mkOption {
      type = lib.types.str; default = "15G";
      description = ''
        Soft per-account cap on the local VFS cache: a background cleaner evicts least-recently-used IDLE
        files to stay under it. It only caps idle files — an OPEN file can't be evicted, so opening a file
        bigger than this (or bigger than free disk) blows past the cap. The real disk backstop is
        cacheMinFreeSpace.
      '';
    };
    cacheMinFreeSpace = lib.mkOption {
      type = lib.types.str; default = "5G";
      description = ''
        Keep at least this much FREE on the disk — rclone evicts idle cached files to stay above it, so
        the cache can't fill the disk in normal use. A single file bigger than the free space still can't
        be fully cached: its read fails (ENOSPC) rather than bricking the disk.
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
    rcPortBase = lib.mkOption {
      type = lib.types.port; default = 5572;
      description = "First rclone --rc port; accounts get rcPortBase, +1, … in sorted-key order (read by the progress watchers).";
    };
    thresholdMB = lib.mkOption {
      type = lib.types.int; default = 16;
      description = "Show the progress dialog only for downloads at/above this size.";
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = (with pkgs; [ rclone fuse3 zenity ]) ++ [ reapTrash ]; # reapTrash → /run/current-system/sw/bin/nextcloud-reap-trash (engine `reap` verb)

    # /etc/nixsurfer holds the fleet's staged secrets, created 0700 root at install for the root-only
    # keys (deploy-key etc.). The mounts run as cfg.user (USER services) and must TRAVERSE this dir to
    # read their own 0600 app-passwords, so widen it to 0711 (traverse, not list) — the root-owned keys
    # keep their 0600 mode and stay unreadable. Re-asserted on every activation (self-healing).
    systemd.tmpfiles.rules = [ "d /etc/nixsurfer 0711 root root - -" ];

    systemd.user.services = lib.listToAttrs (lib.concatMap (a: [
      (lib.nameValuePair "nextcloud-mount-${a.name}" (mountUnit a))
      (lib.nameValuePair "nextcloud-progress-${a.name}" (progressUnit a))
    ]) accounts);
  };
}
