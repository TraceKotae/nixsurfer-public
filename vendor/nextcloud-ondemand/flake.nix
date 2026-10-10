{
  description = "On-demand Nextcloud mounts (rclone VFS) that Dolphin can browse, with thumbnails, without downloading files";

  # Only this flake's own checks and packages use this input. The NixOS module builds everything from
  # the HOST's pkgs, so the plugin always links the KF6/Qt6 the host's session runs. The machines do
  # not take this repo as a flake input at all: it is private, so each config repo carries a pinned
  # copy (see update-vendored) and imports module.nix and pkgs/ from there.
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      ours = import ./pkgs { inherit pkgs; };

      # A two-account configuration, evaluated for real, to hold the module to what it promises.
      example = nixpkgs.lib.nixosSystem {
        inherit system;
        modules = [
          self.nixosModules.default
          {
            boot.loader.grub.enable = false;
            fileSystems."/" = { device = "none"; fsType = "tmpfs"; };
            system.stateVersion = "26.05";
            users.users.alice = { isNormalUser = true; };
            services.nextcloudOndemand = {
              enable = true;
              user = "alice";
              serverUrl = "https://cloud.example.org";
              thumbnails.allowlist.kdeglobals = true;
              accounts.Nextcloud = { username = "alice"; passwordFile = "/etc/secrets/a"; mountPath = "/home/alice/Nextcloud"; };
              accounts.work = {
                username = "alice2"; loginName = "alice@example.org"; passwordFile = "/etc/secrets/b";
                mountPath = "/srv/cloud/work"; cacheDir = "/srv/cloud/.cache/work";
              };
            };
          }
        ];
      };
      cfg = example.config;
    in
    {
      nixosModules.default = ./module.nix;

      packages.${system} = {
        kio-plugin = ours.kioPluginCompileTest;
        inherit (ours) progress thumbnailerUnwrapped mimeOverride;
      };

      checks.${system} = {
        # The one C++ artifact, compiled against this nixpkgs' KF6. A consumer that follows nixpkgs
        # gets the same test against ITS KDE on every bump.
        kio-plugin = ours.kioPluginCompileTest;

        # The override really produces the "discard lower-priority globs" marker (asserted in the build).
        mime-override = ours.mimeOverride;

        # The helper against a fake server and the progress rules: every exit is taken once.
        scripts = ours.scriptTests;

        # What the module writes for two accounts.
        module = pkgs.runCommand "nc-ondemand-module-test"
          {
            mountA = cfg.systemd.user.services."nextcloud-mount-Nextcloud".serviceConfig.ExecStart;
            mountB = cfg.systemd.user.services."nextcloud-mount-work".serviceConfig.ExecStart;
            progressB = cfg.systemd.user.services."nextcloud-progress-work".serviceConfig.ExecStart;
            envB = toString cfg.systemd.user.services."nextcloud-mount-work".serviceConfig.Environment;
            dolphinrc = cfg.environment.etc."xdg/dolphinrc".text;
            kdeglobals = cfg.environment.etc."xdg/kdeglobals".text;
            tmpfiles = toString cfg.systemd.user.tmpfiles.users.alice.rules;
            dataDirs = toString cfg.environment.sessionVariables.XDG_DATA_DIRS;
          } ''
          has() { case "$1" in *"$2"*) ;; *) echo "MISSING [$2] in: $1"; exit 1 ;; esac; }
          hasnot() { case "$1" in *"$2"*) echo "UNEXPECTED [$2] in: $1"; exit 1 ;; esac; }
          has "$mountA" "rclone mount nextcloud: /home/alice/Nextcloud "
          has "$mountA" "--buffer-size 0"
          has "$mountA" "--vfs-read-chunk-size 256k"
          has "$mountA" "--rc-addr 127.0.0.1:5572"
          hasnot "$mountA" "--cache-dir"
          has "$mountB" "--cache-dir /srv/cloud/.cache/work"
          has "$mountB" "--rc-addr 127.0.0.1:5573"
          has "$envB" "NC_LOGIN=alice@example.org"
          has "$envB" "NC_DAVURL=https://cloud.example.org/remote.php/dav/files/alice2/"
          has "$progressB" "--rc-addr 127.0.0.1:5573"
          has "$progressB" "--min-moved-mb 4"
          has "$dolphinrc" 'Plugins[$i]=ncondemandthumbnail,directorythumbnail'
          has "$kdeglobals" 'Plugins[$i]=ncondemandthumbnail,directorythumbnail'
          has "$tmpfiles" "L+ %h/.config/network_mounts"
          has "$dataDirs" "nc-ondemand-mime/share"
          nm="$(echo "$tmpfiles" | sed 's/.* //')"
          has "$(cat "$nm")" 'NfsPaths="/home/alice/Nextcloud/", "/srv/cloud/work/"'
          touch $out
        '';
      };
    };
}
