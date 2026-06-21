# Hardware configuration for archsurfer (Microsoft Surface Pro 7+, Intel Tiger Lake).
# Hand-authored from a live-system hardware audit (NOT nixos-generate-config) because the
# install is driven remotely via nixos-anywhere. After first boot you can run
# `nixos-generate-config --no-filesystems --show-hardware-config` on the target to diff.
#
# Filesystems/mounts are intentionally NOT declared here -- they are produced by disko from
# ./disko.nix (import disko's nixosModule + ./disko.nix in your flake). Declaring
# fileSystems.* here as well would conflict with disko's generated mounts.

{ config, lib, pkgs, modulesPath, ... }:

{
  imports = [ (modulesPath + "/installer/scan/not-detected.nix") ];

  # --- Early boot / initrd --------------------------------------------------
  # nvme = the root SSD (mandatory). xhci_pci / usb_storage / sd_mod / thunderbolt
  # cover USB + Thunderbolt 4 boot media.
  boot.initrd.availableKernelModules = [ "xhci_pci" "thunderbolt" "nvme" "usb_storage" "sd_mod" ];
  # Early KMS so the internal eDP panel lights up during initrd (mirrors Arch's `kms` hook).
  boot.initrd.kernelModules = [ "i915" ];

  # --- Runtime kernel modules -----------------------------------------------
  boot.kernelModules = [ "kvm-intel" ]; # VT-x present
  boot.extraModulePackages = [ ];

  # --- Platform / microcode -------------------------------------------------
  nixpkgs.hostPlatform = lib.mkDefault "x86_64-linux";

  # Intel i5-1135G7 microcode (was \intel-ucode.img on Arch). Tied to redistributable
  # firmware, which you must enable in configuration.nix (see note below).
  hardware.cpu.intel.updateMicrocode = lib.mkDefault config.hardware.enableRedistributableFirmware;

  # --- Belongs in configuration.nix, NOT here (reminders) -------------------
  #   imports = [ nixos-hardware.nixosModules.microsoft-surface-pro-intel ]; # linux-surface kernel + quirks
  #   hardware.enableRedistributableFirmware = true;   # iwlwifi (AX201) firmware -- REQUIRED; no Ethernet port
  #   hardware.graphics.enable = true;                 # Intel Iris Xe (i915)
  #   boot.loader.systemd-boot.enable = true;
  #   boot.loader.efi.canTouchEfiVariables = true;     # UEFI + systemd-boot (Secure Boot is in setup mode)
  #   networking.networkmanager.enable = true;         # + pre-seed Wi-Fi creds, or you lock yourself out
  #   zramSwap = { enable = true; algorithm = "zstd"; }; # 8 GB RAM, no disk swap (matches current)
}
