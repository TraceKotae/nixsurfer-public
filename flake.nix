{
  description = "NixOS configuration for nixsurfer (Microsoft Surface Pro 7+)";

  inputs = {
    # NixOS 26.05 "Yarara" (current stable as of 2026-06). Swap for nixos-unstable
    # or a newer release here; keep system.stateVersion in configuration.nix in sync.
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

    # linux-surface kernel + firmware + quirks. Tracks all releases from master.
    nixos-hardware.url = "github:NixOS/nixos-hardware/master";

    disko.url = "github:nix-community/disko";
    disko.inputs.nixpkgs.follows = "nixpkgs";
  };

  outputs = { self, nixpkgs, nixos-hardware, disko, ... }: {
    nixosConfigurations.nixsurfer = nixpkgs.lib.nixosSystem {
      system = "x86_64-linux";
      specialArgs = { inherit self; }; # thread `self` so the engine can stamp the git rev
      modules = [
        # Disk layout — also generates fileSystems.* from disko.nix.
        disko.nixosModules.disko
        ./disko.nix

        # Surface Pro 7+ (Intel): linux-surface kernel, firmware, touch/sensor quirks.
        nixos-hardware.nixosModules.microsoft-surface-pro-intel

        # Hardware audit: initrd modules, Intel microcode, platform.
        ./hardware-configuration.nix

        # System: bootloader, KDE Plasma 6, networking, users, SSH, zram, NetBird, hardening.
        ./configuration.nix

        # The login-triggered local update engine (ADR-0003/0004/0007).
        ./modules/update-engine.nix

        # On-demand Nextcloud mount (rclone VFS) for the fleet user.
        ./modules/nextcloud-mount.nix

        # Dolphin as the file manager + a custom KIO thumbnail plugin: no-download server-preview
        # thumbnails on the on-demand mount (the plugin execs the same thumbnailer libfm-qt used).
        # /etc/xdg/dolphinrc disables KIO's file-reading built-ins so the mount is never downloaded.
        # See ADR-0014.
        ./modules/nextcloud-filemanager.nix

        # Stamp the running config's git revision so the cheap login-time check can compare
        # `git rev-parse HEAD` (pulled) against `nixos-version --json .configurationRevision`.
        # Dirty/unset → "dirty" (never a 40-hex rev) ⇒ the first login prompts once, then
        # self-corrects from the clean-clone build (ADR-0003).
        ({ self, ... }: {
          system.configurationRevision = self.rev or self.dirtyRev or "dirty";
        })
      ];
    };

    # CI gate (ADR-0015): compile-test the custom KIO plugin against each nixpkgs bump, so Renovate's
    # automerge has a real build check (placeholder thumbnailer path — only the C++ compile matters).
    checks.x86_64-linux.kio-nc-thumbnail =
      nixpkgs.legacyPackages.x86_64-linux.kdePackages.callPackage ./kio-nextcloud-thumbnail/package.nix { };
  };
}
