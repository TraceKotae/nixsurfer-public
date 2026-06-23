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

        # System: bootloader, GNOME, networking, users, SSH, zram, NetBird, hardening.
        ./configuration.nix

        # The login-triggered local update engine (ADR-0003/0004/0007).
        ./modules/update-engine.nix

        # On-demand Nextcloud mount (rclone VFS) for the fleet user.
        ./modules/nextcloud-mount.nix

        # PCManFM-Qt as the file manager: native touch (double-tap/scroll) + no-download
        # server-preview thumbnails on the on-demand mount (custom thumbnailer + patched libfm-qt).
        # Replaces Nautilus (sandboxed thumbnailer can't reach the net) and Thunar (GTK3 can't turn
        # a touch double-tap into a double-click). See ADR-0013.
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
  };
}
