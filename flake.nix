{
  description = "NixOS configuration for archsurfer (Microsoft Surface Pro 7+)";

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
    nixosConfigurations.archsurfer = nixpkgs.lib.nixosSystem {
      system = "x86_64-linux";
      modules = [
        # Disk layout — also generates fileSystems.* from disko.nix.
        disko.nixosModules.disko
        ./disko.nix

        # Surface Pro 7+ (Intel): linux-surface kernel, firmware, touch/sensor quirks.
        nixos-hardware.nixosModules.microsoft-surface-pro-intel

        # Hardware audit: initrd modules, Intel microcode, platform.
        ./hardware-configuration.nix

        # System: bootloader, GNOME, networking, users, SSH, zram.
        ./configuration.nix
      ];
    };
  };
}
