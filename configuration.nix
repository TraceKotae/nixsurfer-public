# System configuration for archsurfer (Microsoft Surface Pro 7+).
# Pairs with flake.nix, hardware-configuration.nix and disko.nix.
# Faithful to the previous Arch system: GNOME/Wayland, German keyboard, Europe/Berlin.

{ config, lib, pkgs, ... }:

{
  # --- Boot loader (UEFI + systemd-boot, as on Arch) ------------------------
  boot.loader.systemd-boot.enable = true;
  boot.loader.systemd-boot.configurationLimit = 10; # cap generations so the 1 GiB ESP can't fill
  boot.loader.efi.canTouchEfiVariables = true;
  boot.loader.timeout = 3;

  # --- Networking -----------------------------------------------------------
  networking.hostName = "archsurfer";
  networking.networkmanager.enable = true;
  hardware.enableRedistributableFirmware = true; # iwlwifi firmware for the AX201

  # WARNING: Wi-Fi is the ONLY link (no Ethernet port). Credentials are deliberately NOT
  # committed. Inject them at install time so the tablet is reachable on first boot — see
  # README.md ("Wi-Fi credentials"): drop a NetworkManager *.nmconnection (chmod 600) into
  # ./extra-files and pass `nixos-anywhere --extra-files ./extra-files ...`.

  # --- Localization (from the Arch system) ----------------------------------
  time.timeZone = "Europe/Berlin";
  i18n.defaultLocale = "en_US.UTF-8";
  console.keyMap = "de";
  services.xserver.xkb = {
    layout = "de";
    model = "pc105";
    options = "terminate:ctrl_alt_bksp";
  };

  # --- Desktop: GNOME on Wayland (matches Arch; best touch UX for the Surface) ---
  services.xserver.enable = true;
  services.displayManager.gdm.enable = true;
  services.desktopManager.gnome.enable = true;

  # --- Hardware -------------------------------------------------------------
  hardware.graphics.enable = true;   # Intel Iris Xe (i915)
  hardware.sensor.iio.enable = true; # accelerometer/gyro -> screen auto-rotation (tablet)

  # --- Swap: zram only, no disk swap (matches current) ----------------------
  zramSwap.enable = true;
  zramSwap.algorithm = "zstd"; # default memoryPercent = 50 (~4 GiB on 8 GiB RAM)

  # --- Users ----------------------------------------------------------------
  users.users.daniel = {
    isNormalUser = true;
    description = "Daniel";
    extraGroups = [ "wheel" "networkmanager" "video" ];
    # Set a real credential before installing (see README), then drop initialPassword:
    #   hashedPassword = "...";                        # from: mkpasswd -m sha-512
    #   openssh.authorizedKeys.keys = [ "ssh-ed25519 AAAA... you@host" ];
    initialPassword = "changeme"; # TEMPORARY — run `passwd` right after first login
  };

  # --- Remote access (reach the tablet over Wi-Fi after install) -------------
  services.openssh.enable = true;
  services.openssh.settings.PasswordAuthentication = true; # set false once a key is in place

  # --- Nix / nixpkgs --------------------------------------------------------
  nix.settings.experimental-features = [ "nix-command" "flakes" ];
  nixpkgs.config.allowUnfree = true;

  # --- A few seed packages (NOT a full list — add what you actually use) -----
  environment.systemPackages = with pkgs; [ git vim wget curl htop ];

  # Initial install version. Do NOT change after install. Keep in sync with nixpkgs (26.05).
  system.stateVersion = "26.05";
}
