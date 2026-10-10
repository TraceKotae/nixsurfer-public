# module.nix — on-demand Nextcloud mounts (rclone VFS) whose folders can be browsed in Dolphin, with
# thumbnails, without downloading the files in them.
#
# Per account, two user services (run as `user`, skipped by every other user manager):
#   nextcloud-mount-<name>     rclone mount of the account's WebDAV root, files fetched when opened
#   nextcloud-progress-<name>  a progress dialog for transfers that really move a lot (pkgs/progress.py)
#
# "Browsing downloads nothing" rests on four things, each one closing a different way a file gets
# read without anyone opening it. docs/adr/0001 has the measurements behind them.
#
#   1. What a read costs (readFlags below). Everything that wants a file's TYPE reads its first
#      16 KiB. With rclone's defaults that small read brought 17 MB over the wire. Now it brings
#      a quarter of a megabyte.
#   2. Slow path (network_mounts). KDE's folder previews look INSIDE every visible subfolder and
#      work out the type of up to 500 files there, before checking whether any thumbnail plugin
#      may run. Declared as a network file system, the mount gets no folder previews and KDE
#      decides types there by name alone.
#   3. One type per name (pkgs/mime). "*.png" names two types in shared-mime-info, and Qt reads the
#      file whenever a name does not name exactly one.
#   4. The plugin allowlist. KIO's own image and video thumbnailers read the whole file. Only our
#      plugin (server-rendered previews) and directorythumbnail may run.
#
# What is left: a file in the folder you are looking at whose name names no type or several
# (.exe, .iso, .opus, part 2 of a split archive) still gets one 16 KiB read, which is 1. above.
{ config, lib, pkgs, ... }:

let
  cfg = config.services.nextcloudOndemand;
  ours = import ./pkgs { inherit pkgs lib; };

  # Every per-account path and port, derived once. attrNames is sorted, so the --rc ports are
  # stable: the first account gets rcPortBase, the next +1, and so on.
  accounts = lib.imap0 (i: name:
    let a = cfg.accounts.${name}; in {
      inherit name;
      inherit (a) username loginName passwordFile mountPath cacheDir;
      rcAddr = "127.0.0.1:${toString (cfg.rcPortBase + i)}";
      davUrl = "${cfg.serverUrl}/remote.php/dav/files/${a.username}/";
    }) (lib.attrNames cfg.accounts);

  # The table the thumbnail helper routes by and the self-test walks. It names where each app
  # password lives, never the password.
  table = map (a: {
    inherit (a) name;
    mount = a.mountPath;
    server = cfg.serverUrl;
    login = a.loginName;
    pwfile = a.passwordFile;
    rc = a.rcAddr;
  }) accounts;

  # systemd expands "%" specifiers in every unit setting and "$" variables in command lines.
  inEnv = lib.replaceStrings [ "%" ] [ "%%" ];
  inExec = lib.replaceStrings [ "%" "$" ] [ "%%" "$$" ];

  thumbnailer = ours.mkThumbnailer table;
  kioPlugin = ours.mkKioPlugin thumbnailer;
  previewPlugins = [ "ncondemandthumbnail" "directorythumbnail" ];
  selftest = ours.mkSelftest { inherit table kioPlugin thumbnailer previewPlugins; };

  # 1. What a read costs. After ANY read rclone keeps pulling --buffer-size (default 16 MiB) ahead,
  # inside one range request of --vfs-read-chunk-size (default 128 MiB) that the server goes on
  # answering. Measured on the wire against a real server, for one 16 KiB read of a 161 MB file:
  #
  #     rclone's defaults                              17.5 MB arrive
  #     --buffer-size 0                                 4.2 MB arrive (rclone keeps 64 KiB and reports
  #                                                     only that; the rest is received and dropped)
  #     --buffer-size 0 --vfs-read-chunk-size 256k      259 KiB arrive
  #
  # So it takes both. Nextcloud's stock nginx config holds 256 KiB of a response in memory
  # (fastcgi_buffers 64 4K, no temp file), so an answer of this size should leave its PHP worker
  # free at once. That last part is read from the config, not measured.
  #
  # The price is paid when a file is really opened: the first requests are small and double from
  # there (256k, 512k, 1M, ...). Over a 3.6 MB/s link a 5 MB photo took 1.95 s instead of 1.75 s
  # and a 9.4 MB one 3.5 s instead of 3.0 s; a 36 MB video came at 3.0 MB/s. A machine that would
  # rather have it the other way can append its own value through extraMountFlags.
  readFlags = [ "--buffer-size 0" "--vfs-read-chunk-size 256k" ];

  # 2. Slow path. KDE reads this list from the user's config directory only (kcoreaddons
  # knetworkmounts.cpp: no system-wide fallback), and matches by prefix. Every entry ends in "/":
  # KDE writes the file back to add a missing one, and this file is a read-only link.
  networkMounts = pkgs.writeText "network_mounts" ''
    [General]
    NfsPaths=${lib.concatMapStringsSep ", " (a: ''"${a.mountPath}/"'') accounts}
  '';

  # 4. The allowlist. `[$i]` makes the key immutable: without it, ticking a box on Dolphin's
  # Previews page writes the user's own list, which wins, and the file-reading plugins are back
  # with nothing to show for it.
  allowlist = ''
    [PreviewSettings]
    Plugins[$i]=${lib.concatStringsSep "," previewPlugins}
  '';

  # ONE generic prep, parameterised through the unit's Environment: check the secret is there, clear
  # a FUSE endpoint a crash left behind, make the mount point, and render rclone.conf into the
  # unit's RuntimeDirectory (tmpfs, 0700) with the app password in rclone's obscured form.
  mountPrep = pkgs.writeShellScript "nextcloud-mount-prep" ''
    set -euo pipefail
    if [ ! -r "$NC_PWFILE" ]; then
      echo "nextcloud-mount: app password $NC_PWFILE is missing or unreadable" >&2
      echo "  stage it (mode 600, owned by ${cfg.user})." >&2
      exit 1
    fi
    umask 077
    /run/wrappers/bin/fusermount3 -uz "$NC_MOUNTPOINT" 2>/dev/null || true
    ${pkgs.coreutils}/bin/mkdir -p "$NC_MOUNTPOINT"
    conf="$RUNTIME_DIRECTORY/rclone.conf"
    pass="$(${pkgs.rclone}/bin/rclone obscure "$(${pkgs.coreutils}/bin/cat "$NC_PWFILE")")"
    {
      echo "[nextcloud]"
      echo "type = webdav"
      echo "url = $NC_DAVURL"
      echo "vendor = nextcloud"
      echo "user = $NC_LOGIN"
      echo "pass = $pass"
    } > "$conf"
  '';

  # Purges the freedesktop .Trash-<uid> folders KDE and gio drop at each mount's root, which rclone
  # faithfully uploads (it cannot filter writes through a mount). What is purged goes to Nextcloud's
  # own "Deleted files", so it stays recoverable. Prints "<files>\t<bytes>" in total on stdout and a
  # line per folder on stderr. Best-effort on purpose (no set -e): one bad account must not hide the
  # others, and the caller always gets a total. Uses a throwaway rclone.conf, so it does not need the
  # mount to be up. The name is fixed: the laptops' update engine calls it by name.
  reapTrash = pkgs.writeShellScriptBin "nextcloud-reap-trash" ''
    export PATH=${lib.makeBinPath (with pkgs; [ rclone jq gnugrep coreutils ])}:$PATH
    total_files=0
    total_bytes=0
    reap_account() { # $1=davUrl  $2=login  $3=appPwFile  $4=label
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
      "reap_account ${lib.escapeShellArg a.davUrl} ${lib.escapeShellArg a.loginName} ${lib.escapeShellArg a.passwordFile} ${lib.escapeShellArg a.name}"
    ) accounts}
    printf '%s\t%s\n' "$total_files" "$total_bytes"
  '';

  mountUnit = a: {
    description = "On-demand Nextcloud mount (${a.name})";
    wantedBy = [ cfg.startWith ];
    unitConfig.ConditionUser = cfg.user;   # this user only; the greeter's and root's managers skip it
    serviceConfig = {
      Type = "simple";   # rclone stays in the foreground; the progress watcher retries the rc API itself
      RuntimeDirectory = "nextcloud-mount-${a.name}";   # /run/user/UID/nextcloud-mount-<name> (tmpfs)
      RuntimeDirectoryMode = "0700";
      # /run/wrappers/bin first: the setuid fusermount3 an unprivileged FUSE mount needs.
      Environment = [
        "PATH=/run/wrappers/bin:/run/current-system/sw/bin"
        "NC_LOGIN=${inEnv a.loginName}"
        "NC_DAVURL=${inEnv a.davUrl}"
        "NC_PWFILE=${inEnv a.passwordFile}"
        "NC_MOUNTPOINT=${inEnv a.mountPath}"
      ];
      ExecStartPre = "${mountPrep}";
      ExecStart = lib.concatStringsSep " " ([
        "${pkgs.rclone}/bin/rclone mount nextcloud: ${inExec a.mountPath}"
        "--config %t/nextcloud-mount-${a.name}/rclone.conf"
      ] ++ lib.optional (a.cacheDir != null) "--cache-dir ${inExec a.cacheDir}" ++ [
        "--vfs-cache-mode full"
        "--vfs-cache-max-size ${cfg.cacheMaxSize}"
        "--vfs-cache-min-free-space ${cfg.cacheMinFreeSpace}"
        "--vfs-cache-max-age ${cfg.cacheMaxAge}"
        "--vfs-cache-poll-interval 1m"
        "--dir-cache-time ${cfg.dirCacheTime}"
      ] ++ readFlags ++ [
        "--rc --rc-addr ${a.rcAddr} --rc-no-auth"
        "--umask 077"
        "--log-level INFO"
      ] ++ cfg.extraMountFlags);
      ExecStop = "-/run/wrappers/bin/fusermount3 -uz ${inExec a.mountPath}";
      Restart = "on-failure";
      RestartSec = "10s";
    };
  };

  progressUnit = a: {
    description = "Progress dialog for large Nextcloud transfers (${a.name})";
    after = [ "nextcloud-mount-${a.name}.service" ];
    wants = [ "nextcloud-mount-${a.name}.service" ];
    partOf = [ "graphical-session.target" ];
    wantedBy = [ cfg.progress.startWith ];
    unitConfig.ConditionUser = cfg.user;
    path = [ pkgs.zenity ];
    serviceConfig = {
      ExecStart = lib.concatStringsSep " " [
        "${ours.progress}/bin/nc-ondemand-progress"
        "--rc-addr ${a.rcAddr}"
        "--threshold-mb ${toString cfg.progress.thresholdMB}"
        "--min-moved-mb ${toString cfg.progress.minMovedMB}"
        "--title ${lib.escapeShellArg "Nextcloud (${a.name})"}"
      ];
      Restart = "on-failure";
      RestartSec = "5s";
    };
  };

in {
  options.services.nextcloudOndemand = {
    enable = lib.mkEnableOption "on-demand Nextcloud mounts (rclone VFS) with no-download thumbnails in Dolphin";

    user = lib.mkOption {
      type = lib.types.str;
      description = "Local user whose session runs the mounts and the progress dialogs.";
    };
    serverUrl = lib.mkOption {
      type = lib.types.str;
      example = "https://cloud.example.org";
      description = "Nextcloud base URL, no trailing slash; shared by all accounts.";
    };
    startWith = lib.mkOption {
      type = lib.types.str;
      default = "default.target";
      description = ''
        The user target the mounts start with. Name a later one when the app passwords live
        somewhere that is not there at login (a credential store that is unlocked afterwards).
      '';
    };

    accounts = lib.mkOption {
      default = { };
      description = "Nextcloud accounts to mount on demand. The key names the units and labels the dialogs.";
      type = lib.types.attrsOf (lib.types.submodule ({ config, ... }: {
        options = {
          username = lib.mkOption {
            type = lib.types.str;
            description = "Nextcloud USER ID (case-sensitive; it is part of the WebDAV path). Not the display name.";
          };
          loginName = lib.mkOption {
            type = lib.types.str;
            default = config.username;
            defaultText = lib.literalExpression "username";
            description = ''
              Login for HTTP auth. Nextcloud binds an app password to the LOGIN NAME used when it was
              minted (the dialog shows it, often the e-mail address), while the WebDAV path needs the
              user ID. They are equal by default; set this when they differ, or auth answers 401.
            '';
          };
          passwordFile = lib.mkOption {
            type = lib.types.str;
            description = ''
              File holding an app password (not the account password), staged outside the repo, mode
              600, owned by `user`. Mint one in Nextcloud under Security, Devices & sessions.
            '';
          };
          mountPath = lib.mkOption {
            type = lib.types.str;
            example = "/home/alice/Nextcloud";
            description = "Absolute path the account mounts at.";
          };
          cacheDir = lib.mkOption {
            type = lib.types.nullOr lib.types.str;
            default = null;
            description = "rclone's cache directory for this account; null keeps rclone's default (~/.cache/rclone).";
          };
        };
      }));
    };

    cacheMaxSize = lib.mkOption {
      type = lib.types.str;
      default = "15G";
      description = ''
        Soft cap on each account's local cache: least-recently-used IDLE files are evicted to stay
        under it. An OPEN file cannot be evicted, so one bigger than this goes past the cap; the real
        backstop for the disk is cacheMinFreeSpace.
      '';
    };
    cacheMinFreeSpace = lib.mkOption {
      type = lib.types.str;
      default = "5G";
      description = ''
        Free space to keep on the cache's disk: idle cached files are evicted to stay above it. A
        single file bigger than the free space cannot be cached whole; reading it fails (ENOSPC)
        instead of filling the disk.
      '';
    };
    cacheMaxAge = lib.mkOption {
      type = lib.types.str;
      default = "720h";
      description = "Evict cached files untouched this long.";
    };
    dirCacheTime = lib.mkOption {
      type = lib.types.str;
      default = "5m";
      description = "How long a folder listing is trusted, which is how long a change made elsewhere takes to show up.";
    };
    rcPortBase = lib.mkOption {
      type = lib.types.port;
      default = 5572;
      description = "First rclone --rc port; accounts get rcPortBase, +1, … in sorted-key order.";
    };
    extraMountFlags = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "Further `rclone mount` flags, appended after the module's own (so they win).";
    };

    progress = {
      startWith = lib.mkOption {
        type = lib.types.str;
        default = "graphical-session.target";
        description = "The user target the progress watchers start with.";
      };
      thresholdMB = lib.mkOption {
        type = lib.types.int;
        default = 16;
        description = "Smallest file whose transfer gets a progress dialog.";
      };
      minMovedMB = lib.mkOption {
        type = lib.types.int;
        default = 4;
        description = ''
          Megabytes that must have moved before the dialog shows. A program that peeks at the start
          of a big file starts a transfer of a big file too; this keeps the dialog for the ones that
          really carry the file.
        '';
      };
    };

    thumbnails = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = ''
          Thumbnails on the mounts from the server's rendered previews, and the three settings that
          keep KDE from reading files there. Takes effect at the next login.
        '';
      };
      allowlist = {
        dolphinrc = lib.mkOption {
          type = lib.types.bool;
          default = true;
          description = ''
            Write the plugin allowlist, immutable, to /etc/xdg/dolphinrc. Dolphin, the KDE file dialog
            and the notification applet read it. Turn off only to write `previewPlugins` yourself.
          '';
        };
        kdeglobals = lib.mkOption {
          type = lib.types.bool;
          default = false;
          description = ''
            Also write it to /etc/xdg/kdeglobals, the layer every KDE program falls back to, so a
            program that asks for previews without a list of its own gets this one.
          '';
        };
      };
    };

    previewPlugins = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      readOnly = true;
      description = "The thumbnail plugins that may run: ours and KDE's folder previews. For configs that write the allowlist themselves.";
    };
    kioPlugin = lib.mkOption {
      type = lib.types.package;
      readOnly = true;
      description = "The built KIO plugin, for a session that has to put it on QT_PLUGIN_PATH itself (anything but Plasma).";
    };
  };

  config = lib.mkMerge [
    { services.nextcloudOndemand = { inherit previewPlugins kioPlugin; }; }

    (lib.mkIf cfg.enable {
      assertions = map (a: {
        assertion = lib.hasPrefix "/" a.mountPath && builtins.match ".*[[:space:]\"].*" (a.mountPath + (toString a.cacheDir)) == null;
        message = "services.nextcloudOndemand.accounts.${a.name}: mountPath must be absolute, and mountPath and cacheDir must not contain white space or quotes (they go into a systemd command line).";
      }) accounts;

      environment.systemPackages = [ pkgs.rclone pkgs.fuse3 pkgs.zenity reapTrash ];

      systemd.user.services = lib.listToAttrs (lib.concatMap (a: [
        (lib.nameValuePair "nextcloud-mount-${a.name}" (mountUnit a))
        (lib.nameValuePair "nextcloud-progress-${a.name}" (progressUnit a))
      ]) accounts);
    })

    (lib.mkIf (cfg.enable && cfg.thumbnails.enable) {
      environment.systemPackages = [ thumbnailer kioPlugin selftest ];

      # 2. Slow path: linked into the user's config directory at every login. `L+` replaces whatever
      # is there, so a list edited by hand in System Settings does not survive; this one is the truth.
      systemd.user.tmpfiles.users.${cfg.user}.rules = [
        "L+ %h/.config/network_mounts - - - - ${networkMounts}"
      ];

      # 3. One type per name: a data directory of our own, listed before the profiles' (explicit
      # entries of this variable come first), because the override only works from a directory
      # ahead of the one holding the system's database.
      environment.sessionVariables.XDG_DATA_DIRS = [ "${ours.mimeOverride}/share" ];

      # 4. The allowlist.
      environment.etc."xdg/dolphinrc" = lib.mkIf cfg.thumbnails.allowlist.dolphinrc { text = allowlist; };
      environment.etc."xdg/kdeglobals" = lib.mkIf cfg.thumbnails.allowlist.kdeglobals { text = allowlist; };
    })
  ];
}
