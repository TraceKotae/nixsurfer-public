# System configuration for nixsurfer (Microsoft Surface Pro 7+).
# Pairs with flake.nix, hardware-configuration.nix, disko.nix and modules/update-engine.nix.
# Faithful to the previous Arch system: GNOME/Wayland, German keyboard, Europe/Berlin.

{ config, lib, pkgs, ... }:

{
  # --- Boot loader (UEFI + systemd-boot, as on Arch) ------------------------
  boot.loader.systemd-boot.enable = true;
  boot.loader.systemd-boot.configurationLimit = 10; # cap generations so the 1 GiB ESP can't fill
  boot.loader.efi.canTouchEfiVariables = true;
  boot.loader.timeout = 3;

  # --- Networking -----------------------------------------------------------
  networking.hostName = "nixsurfer";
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

  # Trim the stock GNOME suite for weak hardware + an unexperienced user (ADR-0011):
  # cut default apps mum's PoC won't use, and disable heavy background daemons.
  # KEPT: Console (kgx — the engine's terminal), Settings, Calculator, Text Editor, System Monitor,
  # Disk Utility, and basic viewers (loupe/papers/showtime). The file manager is Thunar, not
  # Nautilus (Nautilus is excluded in modules/nextcloud-thunar.nix — its sandboxed thumbnailer
  # can't fetch Nextcloud previews; Tumbler can).
  environment.gnome.excludePackages = with pkgs; [
    epiphany gnome-music gnome-maps gnome-weather gnome-contacts gnome-calendar
    gnome-clocks gnome-characters gnome-logs gnome-connections simple-scan
    baobab gnome-tecla gnome-font-viewer yelp decibels snapshot sushi seahorse
    gnome-tour gnome-user-docs gnome-color-manager
  ];
  services.gnome = {
    localsearch.enable = false;             # Tracker file indexing — constant CPU/IO on 8 GB
    tinysparql.enable = false;              # Tracker store (nothing left to index)
    rygel.enable = false;                   # DLNA media server — unused
    gnome-remote-desktop.enable = false;    # we reach the box via SSH/NetBird
    gnome-user-share.enable = false;        # local WebDAV/file sharing — unused
    gnome-online-accounts.enable = false;   # no online-account sync (no Evolution/Calendar)
    gnome-initial-setup.enable = false;     # user is provisioned declaratively; skip the wizard
    gnome-browser-connector.enable = false; # extensions.gnome.org connector — unused
  };
  # The gnome module hard-enables evolution-data-server, which UNCONDITIONALLY installs the
  # Evolution app bundle (+ addressbook/calendar daemons). No mail/calendar/contacts here, so
  # force the whole backend off — app and daemons are dead weight on 8 GB.
  programs.evolution.enable = false;
  services.gnome.evolution-data-server.enable = lib.mkForce false;
  services.dleyna.enable = false; # DLNA/UPnP backend (rygel family) — unused

  # GNOME opens the Activities overview ("choose your workspace") at every login, which frames
  # the autostart update window. The no-overview extension makes login go straight to the active
  # desktop (a better default for an unexperienced user anyway).
  programs.dconf.profiles.user.databases = [
    {
      settings = {
        "org/gnome/shell".enabled-extensions = [ "no-overview@fthx" ];
        # Lock the screen only after 1 h idle — the 5-minute default was locking too eagerly.
        "org/gnome/desktop/session".idle-delay = lib.gvariant.mkUint32 3600;
      };
    }
  ];

  # --- Touch: keep double-click, but make double-TAP actually register ------
  # On the touchscreen two taps almost never land within GTK's default
  # gtk-double-click-distance (5 px), so GTK scores them as two single clicks and a
  # double-tap never opens a folder — Thunar is practically unusable by touch alone.
  # (GNOME Files/Nautilus was GTK4 and tolerated this; Thunar is GTK3 and doesn't.)
  # Single-click-to-open would "fix" it but mis-fires constantly while finger-
  # scrolling, so instead we widen the allowed distance. This key is NOT in
  # org.gnome.desktop.interface, so on Wayland GTK reads it from settings.ini (not
  # gsettings); /etc/xdg is on XDG_CONFIG_DIRS, so this is the system-wide default
  # (GTK merges settings.ini per-key, so themes/other keys are untouched). 30 px is
  # forgiving for imprecise taps while the 400 ms time window still guards accidental
  # opens; lower toward ~20 if compact list-view rows ever double-fire. GTK3 is the
  # actual fix for Thunar; GTK4 gets the same value for consistency.
  environment.etc."xdg/gtk-3.0/settings.ini".text = ''
    [Settings]
    gtk-double-click-distance=30
  '';
  environment.etc."xdg/gtk-4.0/settings.ini".text = ''
    [Settings]
    gtk-double-click-distance=30
  '';

  # --- Hardware -------------------------------------------------------------
  hardware.graphics.enable = true;   # Intel Iris Xe (i915)
  hardware.sensor.iio.enable = true; # accelerometer/gyro -> screen auto-rotation (tablet)

  # Suspend/resume (s2idle): the Pro 7+ (Tiger Lake) hangs with a black screen on resume — this
  # panel's PSR2 path is implicated (kernel logs "Selective fetch area calculation failed in pipe
  # A"). Disabling Panel Self Refresh is the standard, low-risk fix for black-screen-on-resume.
  # This is a kernel cmdline change → it needs a REBOOT to take effect (a `switch` alone won't).
  boot.kernelParams = [ "i915.enable_psr=0" ];

  # --- Swap: zram only, no disk swap (matches current) ----------------------
  zramSwap.enable = true;
  zramSwap.algorithm = "zstd"; # default memoryPercent = 50 (~4 GiB on 8 GiB RAM)

  # --- Users ----------------------------------------------------------------
  # No password in the repo (ADR-0006): the hash is staged at install via --extra-files at
  # /etc/nixsurfer/daniel-pw (mkpasswd -m sha-512). NixMain's key (keys/nixmain.pub) is trusted
  # for admin/recovery over the mesh.
  users.mutableUsers = true; # daniel may change his own password after first login
  users.users.daniel = {
    isNormalUser = true;
    description = "Daniel";
    extraGroups = [ "wheel" "networkmanager" "video" ];
    hashedPasswordFile = "/etc/nixsurfer/daniel-pw";
    openssh.authorizedKeys.keyFiles = [ ./keys/nixmain.pub ];
  };
  # Root login is key-only (PermitRootLogin below); trust NixMain so nixos-anywhere re-installs
  # and break-glass recovery work.
  users.users.root.openssh.authorizedKeys.keyFiles = [ ./keys/nixmain.pub ];

  # --- Remote access (reach the tablet over Wi-Fi / the mesh after install) --
  services.openssh.enable = true;
  services.openssh.settings.PasswordAuthentication = false; # key-only (ADR-0006)
  services.openssh.settings.PermitRootLogin = "prohibit-password"; # root via key only

  # --- Mesh: NetBird friend-peer agent (ADR-0008) ---------------------------
  # Identity, policies and setup keys are owned in manamesh's Terraform; this host only runs
  # the agent. Enrollment uses a one-time setup key staged at install (--extra-files); it
  # reconnects from /var/lib/netbird-mesh afterwards. The update engine is mesh-INDEPENDENT
  # (git pull rides plain HTTPS), so a mesh outage never blocks updates.
  services.netbird.ui.enable = false;
  services.netbird.clients.mesh = {
    port = 51820;
    interface = "wt0";
    autoStart = true;
    hardened = false;        # service-consumer laptop: allow mesh split-DNS resolution
    openFirewall = true;     # inbound UDP for P2P hole-punching
    login = {
      enable = true;
      setupKeyFile = "/etc/nixsurfer/netbird-setup-key"; # staged at install; optional
    };
  };

  # --- Update engine (modules/update-engine.nix; ADR-0003/0004/0007) --------
  nixsurfer.updateEngine.enable = true;

  # --- Nextcloud: on-demand mount + server-preview thumbnails (modules/nextcloud-*.nix) -----
  nixsurfer.nextcloud.enable = true; # cache 15G / keep 5G disk free (fleet defaults)

  # --- Nix / nixpkgs --------------------------------------------------------
  nix.settings.experimental-features = [ "nix-command" "flakes" ];
  nix.settings.max-jobs = 2; # tame the rare 8 GB Surface-kernel compile (ADR-0005)
  nixpkgs.config.allowUnfree = true;

  # --- Packages: CLI seeds + browsers (Firefox + Brave, per the trim choice) -
  environment.systemPackages = with pkgs; [ git vim wget curl htop firefox brave gnomeExtensions.no-overview ];

  # Initial install version. Do NOT change after install. Keep in sync with nixpkgs (26.05).
  system.stateVersion = "26.05";
}
