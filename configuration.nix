# System configuration for nixsurfer (Microsoft Surface Pro 7+).
# Pairs with flake.nix, hardware-configuration.nix, disko.nix and modules/update-engine.nix.
# Was the Arch lineage's GNOME/Wayland; now KDE Plasma 6/Wayland (ADR-0014). German keyboard, Europe/Berlin.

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

  # DNS: systemd-resolved is the unicast resolver, with its OWN mDNS responder OFF. avahi (printing,
  # below) is already this host's mDNS responder; running two collides on <host>.local during wifi
  # bring-up and can wedge the resolver, silently killing ALL DNS — including NetBird mesh DNS (the
  # symptom that bit us here, and nixmain/zaneyos before us after enabling printing/avahi). So: avahi
  # owns mDNS, resolved owns unicast (Mullvad DoT upstream + NetBird split-DNS), and NM doesn't shove
  # DHCP-provided DNS into resolved.
  #
  # Upstream is Mullvad's no-log resolver over DNS-over-TLS. The plain-Do53 194.242.2.x endpoint
  # answers ONLY inside a Mullvad tunnel; the DoT endpoint (:853, SNI dns.mullvad.net) is publicly
  # reachable, so it works both ON and OFF the exit node with no exit-pod dependency — and unlike the
  # mesh-pushed Do53 resolver (removed estate-side in manamesh #495 / ADR-0037) it never leaves the
  # tablet stuck reaching a resolver it can't. DNSOverTLS = "opportunistic" NOT "true" on purpose:
  # NetBird owns per-link DNS on wt0 for manamesh.org, and strict DoT would try to force TLS on that
  # link too and break mesh-name resolution — opportunistic falls back to Do53 there. Tighten to
  # "true" only after confirming (resolvectl status) mesh names still resolve. Caveat for hostile
  # Wi-Fi: a captive portal that blocks :853 can't be escaped via Do53 (Mullvad's :53 is tunnel-only),
  # so portal logins may need the exit toggled or a temporary resolver; systemd's built-in fallback is
  # left enabled as the escape hatch (set settings.Resolve.FallbackDNS = "" for strict no-log if you
  # accept that fragility).
  services.resolved = {
    enable = true;
    settings.Resolve = {
      DNSOverTLS = "opportunistic";
      MulticastDNS = false;
    };
  };
  networking.networkmanager.dns = lib.mkForce "none";
  # `dns = "none"` alone is NOT enough: NM still registers each link's DHCP DNS with resolved over
  # D-Bus, and resolved prefers a DefaultRoute link (e.g. the Wi-Fi router 192.168.8.1) over the
  # global servers — so the global DoT below would be BYPASSED and lookups would leak to the LAN
  # resolver in cleartext (verified on-device 2026-07-14: github.com resolved via 192.168.8.1, not
  # the global servers). systemd-resolved = false stops that hand-off, so resolved answers everything
  # via the global Mullvad DoT (+ wt0 for manamesh.org). Captive-portal DHCP DNS is then ignored too;
  # systemd's built-in fallback (kept enabled) is the escape hatch.
  networking.networkmanager.settings.main.systemd-resolved = false;
  networking.nameservers = [ "194.242.2.2#dns.mullvad.net" "194.242.2.3#dns.mullvad.net" ];

  # WARNING: Wi-Fi is the ONLY link (no Ethernet port). Credentials are deliberately NOT
  # committed. Inject them at install time so the tablet is reachable on first boot — see
  # README.md ("Wi-Fi credentials"): drop a NetworkManager *.nmconnection (chmod 600) into
  # ./extra-files and pass `nixos-anywhere --extra-files ./extra-files ...`.

  # --- Localization (from the Arch system) ----------------------------------
  time.timeZone = "Europe/Berlin";
  i18n.defaultLocale = "en_US.UTF-8";
  # Generate de_DE too: LibreOffice runs with LC_CTYPE=de_DE.UTF-8 (see the wrapper below) so
  # new documents default to German — without a generated locale, setlocale silently falls
  # back to C and the doc-language default stays English.
  i18n.supportedLocales = [ "C.UTF-8/UTF-8" "en_US.UTF-8/UTF-8" "de_DE.UTF-8/UTF-8" ];
  console.keyMap = "de";
  services.xserver.xkb = {
    layout = "de";
    model = "pc105";
    options = "terminate:ctrl_alt_bksp";
  };

  # --- Desktop: KDE Plasma 6 on Wayland (ADR-0014; Windows-like for the PoC, native Dolphin FM) ---
  # GDM (not SDDM) stays as the display manager: GDM's Wayland greeter has a working on-screen
  # keyboard, whereas SDDM's is broken on NixOS Plasma 6 — and login OSK is essential on a
  # keyboard-less tablet. xserver stays for XWayland + an X11 fallback session.
  services.xserver.enable = true;
  services.displayManager.gdm.enable = true;
  services.desktopManager.plasma6.enable = true;
  services.desktopManager.plasma6.enableQt5Integration = false; # no Qt5 app in use — drop the Qt5 libs

  # Trim the stock Plasma suite for weak hardware + an unexperienced user (ADR-0014; mirrors the old
  # GNOME trim). KEPT: Dolphin (the FM — modules/nextcloud-filemanager.nix), Okular (PDF), Konsole,
  # Kate, Gwenview, Ark, Spectacle, System Settings, Plasma System Monitor.
  environment.plasma6.excludePackages = with pkgs.kdePackages; [
    elisa                       # music player — unused (cf. dropped gnome-music)
    khelpcenter                 # help center — unused (cf. dropped yelp)
    plasma-browser-integration  # browser-extension bridge — unused (we use Firefox/Brave directly)
    oxygen                      # legacy theme — unused (Breeze is the default)
    kdeconnect-kde              # phone-pairing daemon — unused on the PoC
    plasma-vault                # encrypted vaults — unused
    krdp                        # KDE's RDP server — unused; admin is SSH/NetBird, ad-hoc GUI support is RustDesk (ADR-0016)
  ];

  # Plasma tuning, declarative via /etc/xdg (KDE reads it as the system-default config layer, so no
  # home-manager/plasma-manager needed). These set fleet DEFAULTS the user can still override.
  environment.etc."xdg/baloofilerc".text = ''
    [Basic Settings]
    Indexing-Enabled=false
  '';                                       # Baloo = Plasma's file indexer (Tracker analog); off on 8 GB
  environment.etc."xdg/kscreenlockerrc".text = ''
    [Daemon]
    Autolock=true
    Timeout=60
  '';                                       # lock only after 1 h idle (Timeout is in MINUTES) — was the GNOME idle-delay
  # On-screen keyboard for the in-session Plasma Wayland compositor. This is the main touch risk vs
  # GNOME (maliit is less turnkey on NixOS) — VERIFY on-device; GDM covers the login screen regardless.
  # If the in-session keyboard doesn't appear, confirm the maliit .desktop basename on the device.
  environment.etc."xdg/kwinrc".text = ''
    [Wayland]
    InputMethod=${pkgs.maliit-keyboard}/share/applications/com.github.maliit.keyboard.desktop
  '';

  # German layout for the maliit on-screen keyboard. The physical keyboard's layout comes from
  # services.xserver.xkb (de) above; maliit has its OWN layouts and defaults to English, so set its
  # gschema (org.maliit.keyboard.maliit) via a dconf default. de QWERTZ (ä/ö/ü/ß) ships with maliit.
  programs.dconf.enable = true;
  programs.dconf.profiles.user.databases = [
    {
      settings."org/maliit/keyboard/maliit" = {
        enabled-languages = [ "de" "en" ];
        active-language = "de";
      };
    }
  ];

  # HiDPI scale for the Surface's 2736x1824 panel (the 1.8x auto-default leaves touch targets small).
  # kscreen-doctor applies it live and KWin persists it per-user (~/.config/kwinoutputconfig.json),
  # but there's no clean SYSTEM-declarative kscreen config without plasma-manager — so a login-time
  # oneshot sets it each graphical session (idempotent; also gives a fresh fleet machine the right
  # scale on first boot). Retries until the output exists.
  systemd.user.services.nixsurfer-display-scale = {
    description = "Set the eDP-1 display scale (HiDPI Surface)";
    wantedBy = [ "graphical-session.target" ];
    partOf = [ "graphical-session.target" ];
    after = [ "plasma-kwin_wayland.service" ];
    unitConfig.ConditionUser = "daniel";
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = pkgs.writeShellScript "nixsurfer-display-scale" ''
        kd=${pkgs.kdePackages.libkscreen}/bin/kscreen-doctor
        for _ in $(seq 1 15); do
          if "$kd" -o 2>/dev/null | grep -q eDP-1; then exec "$kd" output.eDP-1.scale.2; fi
          sleep 1
        done
      '';
    };
  };

  # --- Electron apps render natively on Wayland -----------------------------
  # The one thing NixMain does around Discord that transfers here (zaneyos modules/core/system.nix).
  # nixpkgs' Electron wrappers add the Wayland flags only when NIXOS_OZONE_WL is set — discord's
  # adds `--ozone-platform=wayland --enable-features=WaylandWindowDecorations --enable-wayland-ime`
  # — and they guard on WAYLAND_DISPLAY as well, so an X11 fallback session is untouched. Without it
  # every Electron app lands on XWayland, which on this machine costs two things that matter: text
  # is resampled (eDP-1 runs at scale 2, above), and there is no Wayland IME — meaning maliit never
  # comes up, on a tablet whose keyboard detaches. It applies to every Electron app here, brave and
  # gitkraken included; that is deliberate, for the same two reasons.
  #
  # sessionVariables, NOT variables: these land in /etc/pam/environment, and pam_env applies them to
  # the GDM-started session itself (verified on-device — GTK_PATH and LANG arrive exactly that way).
  # /etc/set-environment, which `environment.variables` feeds, would not reach it: that is the same
  # trap the LibreOffice DICPATH wrapper works around below.
  environment.sessionVariables.NIXOS_OZONE_WL = "1";

  # React to KWin tablet-mode changes (org.kde.KWin.TabletModeManager.tabletMode + the tabletModeChanged
  # signal). Two things KWin doesn't get right on the Surface by itself:
  #  1. OSK — show the on-screen keyboard only in TABLET mode (cover folded back / detached), hide it in
  #     LAPTOP mode (cover attached): mirror tabletMode -> VirtualKeyboard.enabled.
  #  2. Rotation — KWin auto-rotates only InTabletMode, so in LAPTOP mode it reapplies the persisted
  #     manual transform, which can get stuck at Rotated90 and flip the screen to portrait on every
  #     keyboard attach. Force rotation.none on the laptop-mode edge (re-persists transform=Normal); in
  #     tablet mode we leave rotation to KWin's sensor auto-rotate.
  # busctl + dbus-monitor + kscreen-doctor only. See the Surface tablet-mode switch (SW_TABLET_MODE) in
  # /proc/bus/input/devices.
  systemd.user.services.nixsurfer-tablet-mode-gate = {
    description = "Gate the on-screen keyboard + lock landscape on KWin tablet mode";
    wantedBy = [ "graphical-session.target" ];
    partOf = [ "graphical-session.target" ];
    after = [ "plasma-kwin_wayland.service" ];
    unitConfig.ConditionUser = "daniel";
    serviceConfig = {
      Restart = "on-failure";
      RestartSec = "5s";
      ExecStart = pkgs.writeShellScript "nixsurfer-tablet-mode-gate" ''
        set -u
        busctl=${pkgs.systemd}/bin/busctl
        kd=${pkgs.kdePackages.libkscreen}/bin/kscreen-doctor
        tabletmode() { "$busctl" --user get-property org.kde.KWin /org/kde/KWin org.kde.KWin.TabletModeManager tabletMode 2>/dev/null | { read -r _ v; printf '%s' "$v"; }; }
        setosk() { "$busctl" --user set-property org.kde.KWin /VirtualKeyboard org.kde.kwin.VirtualKeyboard enabled b "$1" 2>/dev/null || true; }
        laptop() { setosk false; "$kd" output.eDP-1.rotation.none 2>/dev/null || true; }  # keyboard on → OSK off, fixed landscape
        tablet() { setosk true; }                                                          # keyboard off → OSK on, KWin sensor auto-rotates
        # initial sync — wait for KWin's DBus to be answerable
        for _ in $(seq 1 30); do
          case "$(tabletmode)" in true) tablet; break;; false) laptop; break;; esac
          sleep 1
        done
        ${pkgs.dbus}/bin/dbus-monitor --session "type='signal',interface='org.kde.KWin.TabletModeManager',member='tabletModeChanged'" 2>/dev/null |
        while read -r l; do
          case "$l" in *"boolean true"*) tablet;; *"boolean false"*) laptop;; esac
        done
      '';
    };
  };

  # --- Hardware -------------------------------------------------------------
  hardware.graphics.enable = true;   # Intel Iris Xe (i915)
  hardware.sensor.iio.enable = true; # accelerometer/gyro -> screen auto-rotation (tablet)

  # Bluetooth: the AX201's other half. Kernel-side this already worked unaided — the Wi-Fi half is
  # the PCI CNVi at 00:14.3 (iwlwifi), while the Bluetooth companion is a USB device (8087:0026)
  # claimed by btusb, with intel/ibt-19-0-4.sfi loaded from the redistributable firmware enabled
  # above. hci0 has existed since day one. What was missing is userspace: with no BlueZ there is no
  # bluetoothd at all, so nothing could ever pair. Plasma's applet (bluedevil) ships with plasma6
  # and PipeWire (below) already carries the A2DP/HFP sinks, so this one switch finishes the job.
  # NOTE: a controller left soft-blocked in rfkill stays blocked — powerOnBoot only sets BlueZ's
  # Policy.AutoEnable, it does not clear a kernel block. Run `rfkill unblock bluetooth` once after
  # the first switch; systemd-rfkill then persists the unblocked state across reboots.
  hardware.bluetooth.enable = true;
  hardware.bluetooth.powerOnBoot = true;

  # Suspend/resume (s2idle): the Pro 7+ (Tiger Lake) hangs with a black screen on resume — this
  # panel's PSR2 path is implicated (kernel logs "Selective fetch area calculation failed in pipe
  # A"). Disabling Panel Self Refresh is the standard, low-risk fix for black-screen-on-resume.
  # This is a kernel cmdline change → it needs a REBOOT to take effect (a `switch` alone won't).
  boot.kernelParams = [ "i915.enable_psr=0" ];

  # --- Swap: zram only, no disk swap (matches current) ----------------------
  zramSwap.enable = true;
  zramSwap.algorithm = "zstd"; # default memoryPercent = 50 (~4 GiB on 8 GiB RAM)

  # --- Audio: PipeWire (the system audio stack — a first-class concern, owned here) ------
  # Needed for ANY sound regardless of which apps are installed. plasma6 only turns on the bare
  # PipeWire daemon (for the screen-share portal), NOT the audio bridges — so out of the box the
  # tablet has no working sink. We take full ownership: ALSA + the PulseAudio compat layer give every
  # app a sink (Spotify, browsers, system sounds); 32-bit support covers the odd 32-bit binary;
  # wireplumber (the session manager) is on by default; rtkit grants realtime priority.
  security.rtkit.enable = true;
  services.pipewire = {
    enable = true;             # full ownership — don't lean on plasma6's partial mkDefault
    alsa.enable = true;
    alsa.support32Bit = true;
    pulse.enable = true;
  };

  # --- Users ----------------------------------------------------------------
  # No password in the repo (ADR-0006): the hash is staged at install via --extra-files at
  # /etc/nixsurfer/daniel-pw (mkpasswd -m sha-512). NixMain's key (keys/nixmain.pub) is trusted
  # for admin/recovery over the mesh.
  users.mutableUsers = true; # daniel may change his own password after first login
  users.users.daniel = {
    isNormalUser = true;
    description = "Daniel";
    extraGroups = [ "wheel" "networkmanager" "video" "lp" "scanner" ]; # lp/scanner: printing + SANE (ADR-0017)
    hashedPasswordFile = "/etc/nixsurfer/daniel-pw";
    openssh.authorizedKeys.keyFiles = [ ./keys/nixmain.pub ];
  };
  # Root login is key-only (PermitRootLogin below); trust NixMain so nixos-anywhere re-installs
  # and break-glass recovery work.
  users.users.root.openssh.authorizedKeys.keyFiles = [ ./keys/nixmain.pub ];

  # --- Remote access (reach the tablet over Wi-Fi / the mesh after install) --
  services.openssh.enable = true;
  services.openssh.settings.PasswordAuthentication = false; # key-only (ADR-0006)
  services.openssh.settings.KbdInteractiveAuthentication = false; # the only other way in; the estate boxes set it too
  services.openssh.settings.PermitRootLogin = "prohibit-password"; # root via key only

  # Mesh only (ADR-0022 §7): an admin station must not answer :22 on whatever Wi-Fi it is on.
  # openFirewall would open the port on EVERY interface, so it is off and the mesh interface
  # alone gets it — which also means no inbound SSH until the credential store opens.
  # ⚠ This ends ADR-0010's LAN nixos-anywhere reinstall path: reinstall comes over the mesh,
  # or from a live USB with the disk in hand.
  services.openssh.openFirewall = false;
  networking.firewall.interfaces.${config.services.netbird.clients.mesh.interface}.allowedTCPPorts = [ 22 ];

  # --- Admin station: the YubiKey carries the credentials (ADR-0022) --------
  # This machine now edits manamesh's sops secrets and merges to its forge. It is deliberately
  # NOT a sops recipient and holds no admin key of its own: every estate credential lives on the
  # YubiKey Daniel carries, so the unencrypted disk (ADR-0010) still opens nothing by itself.
  #
  # pcscd is the PC/SC daemon age-plugin-yubikey talks to for the PIV slots holding the age
  # identities (manamesh ADR-0009). Without it `sops -d` fails with a plugin error instead of
  # waiting for a touch, so it is the one system-level switch the secret path needs.
  #
  # FIDO2 (the ed25519-sk SSH key) does NOT ride pcscd — it speaks hidraw, which systemd's own
  # uaccess rules already hand to the logged-in console user. Verified on-device 2026-09-20: the
  # key enumerates as /dev/hidraw7 carrying an ACL (crw-rw----+), so no udev package is needed
  # and none is added here.
  services.pcscd.enable = true;

  # --- Mesh: NetBird friend-peer agent (ADR-0008) ---------------------------
  # Identity, policies and setup keys are owned in manamesh's Terraform; this host only runs
  # the agent. Enrollment uses a one-time setup key staged at install (--extra-files); it
  # reconnects from /var/lib/netbird-mesh afterwards. The update engine is mesh-INDEPENDENT
  # (git pull rides plain HTTPS), so a mesh outage never blocks updates.
  services.netbird.ui.enable = false;
  # Exit-node CLIENT (2026-07): flip the firewall's reverse-path filter to "loose". With an exit node
  # enabled, NetBird installs the default route in a SEPARATE policy-routing table while the physical
  # default stays via wlan in the main table — so STRICT rp_filter (the NixOS default) drops the exit's
  # return traffic on wt0, and every reply (DNS first, then all traffic) times out with the exit ON.
  # The module ties "client"/"both" -> networking.firewall.checkReversePath = "loose"; "client" does
  # NOT enable IP forwarding — correct for a host tunnelling only its OWN traffic (not an exit SERVER).
  # This is the exit-ON half of the DNS fix; the exit-OFF half (mesh dropping the on-exit-only Mullvad
  # resolver that answers Do53 only inside a Mullvad tunnel) is manamesh estate ADR-0037 / PR #495.
  # Mesh-agent context: ADR-0008.
  services.netbird.useRoutingFeatures = "client";
  services.netbird.clients.mesh = {
    port = 51820;
    interface = "wt0";
    autoStart = true;        # connects when started — the store takes it off BOOT (credential-store.nix, ADR-0022)
    hardened = false;        # service-consumer laptop: allow mesh split-DNS resolution
    openFirewall = true;     # inbound UDP for P2P hole-punching
    login = {
      enable = true;
      setupKeyFile = "/etc/nixsurfer/netbird-setup-key"; # present only while enrolling
    };
  };
  # The login unit loads the key file as a credential, and a missing file FAILS the unit — every time
  # the daemon starts, which here is at every unlock (credential-store.nix). The one-off key was spent
  # at enrollment (2026-06-21), so the file left on disk only kept the unit green. With the file absent
  # there is nothing to do, so the unit is skipped instead (a skip is not a failure) — megbook's guard.
  systemd.services.netbird-mesh-login.unitConfig.ConditionPathExists = "/etc/nixsurfer/netbird-setup-key";

  # Recover DNS after resume (exit-node fragility, seen 2026-07-14). On wake NetBird's exit tunnel can
  # come back stale, and because DNS rides that tunnel with NO local fallback (systemd-resolved=false in
  # the DNS block above), resolution stays dead until the mesh is bounced. This oneshot runs AFTER resume
  # (ordered `After=suspend.target`, which only completes post-wake since systemd-suspend.service blocks
  # during sleep), lets Wi-Fi settle, probes live DNS, and ONLY if it's still broken restarts netbird-mesh
  # (the proven manual fix `netbird-mesh down && up`) + flushes the resolver cache. Conditional so healthy
  # wakes don't churn the mesh; an async service (not a system-sleep hook) so the retry wait never blocks
  # the resume itself.
  systemd.services.nixsurfer-dns-resume = {
    description = "Recover DNS after resume if the NetBird exit tunnel came back stale";
    after = [ "suspend.target" "hibernate.target" "hybrid-sleep.target" "suspend-then-hibernate.target" ];
    wantedBy = [ "suspend.target" "hibernate.target" "hybrid-sleep.target" "suspend-then-hibernate.target" ];
    path = with pkgs; [ systemd coreutils ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = pkgs.writeShellScript "nixsurfer-dns-resume" ''
        set -u
        # Give NetworkManager a moment to bring Wi-Fi back, then probe live (uncached) DNS a few times.
        sleep 5
        for _ in $(seq 1 5); do
          if resolvectl query --cache=no nixos.org >/dev/null 2>&1; then
            echo "resume: DNS OK — no action."
            exit 0
          fi
          sleep 3
        done
        echo "resume: DNS still down ~20s after wake — restarting netbird-mesh + flushing caches."
        systemctl restart netbird-mesh.service
        sleep 5
        resolvectl flush-caches || true
        if resolvectl query --cache=no nixos.org >/dev/null 2>&1; then
          echo "resume: DNS recovered after netbird-mesh restart."
        else
          echo "resume: DNS STILL down after netbird-mesh restart — may need manual attention."
        fi
      '';
    };
  };

  # --- Update engine (modules/update-engine.nix; ADR-0003/0004/0007) --------
  nixsurfer.updateEngine.enable = true;

  # --- Nextcloud: on-demand mount + server-preview thumbnails (nextcloud-ondemand, ADR-0026) ---
  # One account (daniel) mounted on demand at ~/Nextcloud. Cache 15G / keep 5G of disk free are the
  # module's defaults. `nc-ondemand-selftest` says whether browsing the mount still downloads nothing.
  services.nextcloudOndemand = {
    enable = true;
    user = "daniel";
    serverUrl = "https://nextcloud.manamesh.org";
    accounts.Nextcloud = {
      username = "daniel";
      mountPath = "/home/daniel/Nextcloud";
      # In the credential store, not on the plain disk (ADR-0022) — the path is read from the
      # store module so it is spelled once. The old staged file was removed when it moved.
      passwordFile = "${config.nixsurfer.credentialStore.mountPoint}/nextcloud/app-pw";
    };
  };

  # /etc/nixsurfer holds the fleet's staged secrets, created 0700 root at install for the root-only
  # keys (deploy-key etc.). 0711 lets a user service TRAVERSE it to a 0600 file of its own without
  # listing it; the root-owned keys keep their 0600 mode. Re-asserted on every activation.
  systemd.tmpfiles.rules = [ "d /etc/nixsurfer 0711 root root - -" ];

  # --- Printing & scanning: driverless, network-first (ADR-0017) ------------
  # CUPS + Avahi mDNS auto-discover IPP-Everywhere/AirPrint printers on whatever LAN the tablet is on;
  # sane-airscan does driverless eSCL/WSD scanning. No vendor drivers yet — add one to
  # services.printing.drivers once the printer model is known, if driverless falls short. The user is in
  # lp + scanner (users.users.daniel). GUIs: print-manager (System Settings → Printers) + skanpage, both in
  # systemPackages below.
  #
  # The resident printer, the HP OfficeJet Pro 9120e, lives on the smart-home Wi-Fi, a network this tablet
  # never joins: it is reached over the mesh through probepi, the estate's routing peer there, at its DHCP
  # reservation 192.168.31.7, on IPP over TLS (631) and eSCL over HTTPS (443) alone (manamesh ADR-0093's
  # amendment; ADR-0027 here). mDNS does not cross the mesh, so the queue and the scanner below
  # name that address.
  services.printing.enable = true;                       # CUPS
  services.ipp-usb.enable = true;                         # driverless USB-IPP printers (harmless if none attached)
  services.avahi = {
    enable = true;
    nssmdns4 = true;                                      # resolve .local for printer/scanner discovery
    openFirewall = true;                                  # UDP 5353 (mDNS) — LAN-scoped
  };
  # A PERMANENT default queue for the HP is needed because apps (Brave, LibreOffice) only list permanent
  # CUPS queues, not CUPS's transient DNS-SD discoveries — that was the "Ctrl+P offers Save-to-PDF only"
  # symptom.
  #
  # Not hardware.printers.ensurePrinters: it runs `lpadmin -m everywhere`, which must REACH the printer to
  # build the driverless PPD and fails the activation when it cannot — and the printer's only way here is
  # the mesh, which opens with the credential store, after login (ADR-0022). So this oneshot builds the
  # queue when the printer answers and otherwise waits for the next boot; a queue that already exists only
  # has its address checked — the one from before named the printer by mDNS (`dnssd://`), and moves over.
  # Never fails the boot. Same imperative-config-via-service pattern as nixsurfer-display-scale /
  # nixsurfer-tablet-mode-gate.
  systemd.services.nixsurfer-printer = {
    description = "Ensure the HP OfficeJet driverless CUPS queue, reached through probepi";
    after = [ "cups.service" "network-online.target" ];
    wants = [ "network-online.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = { Type = "oneshot"; RemainAfterExit = true; };
    script = ''
      lpadmin=${pkgs.cups}/bin/lpadmin
      lpstat=${pkgs.cups}/bin/lpstat
      name=HP_OfficeJet_Pro_9120e
      uri='ipps://192.168.31.7/ipp/print'
      # already present (persists in /etc/cups) → make sure it names the routed address, make it the default
      if "$lpstat" -p "$name" >/dev/null 2>&1; then
        if [ "$("$lpstat" -v "$name")" = "device for $name: $uri" ]; then
          echo "queue $name present at $uri"
        else
          "$lpadmin" -p "$name" -v "$uri"
          echo "queue $name present, its address moved to $uri"
        fi
        "$lpadmin" -d "$name"
        exit 0
      fi
      # absent → build the IPP-Everywhere (driverless) PPD from the printer itself, once it answers
      for _ in $(seq 1 6); do
        if "$lpadmin" -p "$name" -E -v "$uri" -m everywhere -D "HP OfficeJet Pro 9120e" -L "Home"; then
          "$lpadmin" -d "$name"
          echo "queue $name built from the printer at $uri"
          exit 0
        fi
        sleep 5
      done
      echo "printer at $uri not reachable yet (the mesh opens with the credential store); will retry next boot"
    '';
  };
  hardware.sane.enable = true;                           # SANE scanning
  # sane-airscan, and the HP as a fixed eSCL device over HTTPS at its routed address, since its mDNS
  # announcements never reach this tablet. The second package's airscan.conf replaces sane-airscan's own
  # (mkSaneConfig links the later one): that file sets nothing — every line in it a comment — so this one
  # is it plus the device, and discovery stays on for the networks the tablet does join. mkAfter, because
  # services.ipp-usb adds sane-airscan to this list too, after this file's definition: without it
  # sane-airscan comes last and its own file wins again (measured 2026-10-17, the sane-config build log).
  hardware.sane.extraBackends = lib.mkMerge [
    [ pkgs.sane-airscan ]                                # driverless eSCL + WSD (network scanners)
    (lib.mkAfter [
      (pkgs.writeTextDir "etc/sane.d/airscan.conf" ''
        [devices]
        "HP OfficeJet Pro 9120e" = https://192.168.31.7/eSCL
      '')
    ])
  ];
  hardware.sane.disabledDefaultBackends = [ "escl" ];    # let airscan own eSCL (avoid the duplicate backend)

  # --- Nix / nixpkgs --------------------------------------------------------
  nix.settings.experimental-features = [ "nix-command" "flakes" ];
  nix.settings.max-jobs = 2; # tame the 8 GB Surface-kernel compile when it IS local (ADR-0005; rare since ADR-0020)

  # Estate nix cache (ADR-0020 — the accelerator ADR-0005 reserved; manamesh ADR-0060):
  # msa2 pre-builds this repo's main-tip toplevel and serves its store SIGNED on the mesh —
  # so the engine's `nix build` substitutes even the Surface kernel instead of compiling it
  # for hours at throttle temperatures. WHEN it builds changed under this comment: since
  # 2026-08-18 the builder is summoned, never polled, and GitHub cannot reach the topic that
  # summons it — a commit here is pre-built once someone asks, not "within ~15 min of every
  # push" as this used to say. The engine checks before it builds, and asks (ADR-0025). Integrity
  # is the ed25519 narinfo signature below (plain HTTP over WireGuard is deliberate); the
  # cache's priority 30 beats cache.nixos.org's 40, so the mesh is the first stop.
  # NEVER a dependency: off-mesh the name NXDOMAINs instantly (public DNS has no estate
  # records) and the build proceeds exactly as before — connect-timeout/fallback are the
  # degrade knobs, and narinfo-cache-negative-ttl keeps a just-published kernel from
  # being masked by an early miss for an hour. Ops guide: manamesh docs/runbook-nixcache.md.
  nix.settings.extra-substituters = [ "http://nixcache.manamesh.org:5000" ];
  nix.settings.extra-trusted-public-keys = [ "nixcache.manamesh.org-1:vLemMlmb/7Bq7oP6Tzwih/gS1xc2yPQwPWNheh8Qfp4=" ];
  nix.settings.connect-timeout = 5;
  nix.settings.fallback = true;
  nix.settings.narinfo-cache-negative-ttl = 60;

  # Old generations are collected: the engine adds a system generation per consented update, and
  # until 2026-10-21 nothing removed one — 81 since the install, with / at 87%. A weekly run keeps
  # the last 30 days (Daniel); the engine's rollback only ever needs the generation before the
  # current one, and the boot menu shows at most 10 (configurationLimit, which caps only the ESP).
  nix.gc = {
    automatic = true;
    dates = "weekly";
    options = "--delete-older-than 30d";
  };

  nixpkgs.config.allowUnfree = true;

  # Git with LFS wired in system-wide: programs.git installs git and writes /etc/gitconfig with the
  # filter.lfs smudge/clean/process hooks, so cloning an LFS repo transparently fetches its objects
  # for every user (no per-user `git lfs install`). The update engine pins its own pkgs.git; this is
  # for interactive use.
  programs.git = {
    enable = true;
    lfs.enable = true;

    # Who commits from this machine: the vault sessions (ADR-0028) commit the same repos as NixMain,
    # under the same name — NixMain's identity (zaneyos hosts/NixMain/variables.nix). Without one,
    # the first session's commit failed: "Author identity unknown" (2026-10-29). The update engine
    # sets its own author for fleet-logs and is not affected.
    config.user = {
      name = "Daniel";
      email = "daniel@example.org";
    };

    # Make the *upload* half of `git lfs install` ride along with every clone/init, zero-touch:
    # `git clone` runs `git init`, which seeds .git/ from this template — git's stock template with
    # the git-lfs hooks overlaid — so pre-push (object upload) and the post-* hooks land in every new
    # repo with no per-repo `git lfs install`. Downloads already work fleet-wide via filter.lfs above;
    # repos cloned before this aren't retrofitted (run `git lfs install` in them once). Each hook
    # no-ops when git-lfs isn't on PATH — belt-and-suspenders so a git-lfs-less context (e.g. a service
    # with a restricted PATH) gets an inert hook, never a hard error; filter.lfs.required still fails
    # loudly where it matters.
    config.init.templateDir =
      let
        lfsHook = name: pkgs.writeText "git-lfs-hook-${name}" ''
          #!/bin/sh
          command -v git-lfs >/dev/null 2>&1 || exit 0
          exec git lfs ${name} "$@"
        '';
      in
      pkgs.runCommand "git-lfs-template" { } ''
        cp -r ${pkgs.git}/share/git-core/templates "$out"
        chmod -R u+w "$out"
        install -m755 ${lfsHook "pre-push"}      "$out/hooks/pre-push"
        install -m755 ${lfsHook "post-checkout"} "$out/hooks/post-checkout"
        install -m755 ${lfsHook "post-commit"}   "$out/hooks/post-commit"
        install -m755 ${lfsHook "post-merge"}    "$out/hooks/post-merge"
      '';
  };

  # --- Packages: CLI seeds, browsers, and the user's desktop apps -----------
  # maliit-keyboard = the Plasma virtual keyboard referenced by kwinrc above; qtsensors lets Plasma
  # read the accelerometer for tablet auto-rotation. libreoffice-qt6-fresh is the Qt6 VCL build, so it
  # picks up native KDE theming + file dialogs under Plasma (the GTK build wouldn't).
  environment.systemPackages = with pkgs; [
    glab vim wget curl htop                 # CLI seeds (glab = GitLab CLI; git + git-lfs come from programs.git above)
    sops age age-plugin-yubikey yubikey-manager # admin station (ADR-0022): estate secrets, opened by the YubiKey
    # GitHub's CLI, so a PR here opens, waits on the flake check and merges from a terminal. Its
    # token can merge to main here and in meglaptop, and on both a merge is a deploy — so it lives
    # where glab's does: ~/.config/gh is bound into the credential store (credential-store.nix,
    # ADR-0022). Log in with `gh auth login --insecure-storage`: without the flag gh prefers the
    # Secret Service, which on this machine is KWallet — the disk-resident store ADR-0022 rejected.
    # "Insecure" only means a plain file, and that file sits inside the LUKS store.
    gh
    claude-code                            # Anthropic's agentic CLI (version pinned ahead of nixpkgs below; read-only store = no self-update)
    gitkraken                               # Git GUI client (unfree, Electron)
    firefox brave                           # browsers
    thunderbird                             # email
    spotify                                 # music
    # Chat, as on NixMain (zaneyos modules/core/packages.nix — the stable client, not a fork).
    # Unfree, so cache.nixos.org has no binary; unlike the slicer that costs a 22 MiB fetch and a
    # patchelf, not a source build, so it stays in nixpkgs where `main` pins its version.
    # That pin is the thing to know about this package: the store is read-only, so Discord's own
    # updater cannot run, and Discord hard-blocks clients it considers too old (26.05 carries
    # 1.0.138; upstream stable was 1.0.158 the day this landed). What keeps that from bricking the
    # app is nixpkgs' `disableUpdates` (default on), which runs Flathub's own
    # disable-breaking-updates.py at every launch and turns the lockout back into a nag. If a
    # server-side minimum ever wins anyway, the answer is the Flathub build (modules/flatpak.nix,
    # ADR-0024) — not a hand-pinned src like claude-code's, because Discord ships no stable URL
    # shape worth pinning.
    discord                                 # chat (unfree)
    # Matrix, for the estate's own homeserver and the reason it is here: obsidianai, the vault
    # assistant Daniel chats with by text and voice, answers in Matrix rooms (manamesh
    # app/obsidianai). Element Desktop is the client manamesh's app/matrix README names for a
    # desktop, beside Element X on the phone. It is free, so cache.nixos.org has it pre-built, and
    # its wrapper adds the Wayland flags off NIXOS_OZONE_WL above, as discord's does. That README
    # also sets a floor: the Element Call bundled with 1.12.18 crashes once an Element X participant
    # joins; 26.05 carried 1.12.33 the day this landed. matrix.manamesh.org answers only on the
    # mesh (it does from here, measured 2026-11-20), so Element connects once the store has opened
    # the mesh.
    #
    # Its login is behind the touch, and that decides when to start it. Element keeps its access
    # token encrypted on the plain disk under a key it stores through Electron's safeStorage, which
    # on Plasma 6 is KWallet (measured 2026-11-20: "Using storage mode 'encrypted' with backend
    # 'kwallet6'") — and KWallet lives in the store (ADR-0028). So, like Brave, it starts after the
    # unlock. Started before, it cannot read that key, and by its code (not yet seen here) it asks
    # "Failed to load database — Clear data and reload?": No, the default, quits and keeps the
    # session for a start after the unlock; Yes signs it out. Its own setting "Open Element when you
    # log in to your computer" is off by default and stays off — it would start Element before the
    # touch at every login; an Element that starts with the store would be a user unit in
    # nixsurfer.credentialStore.userUnits, the desktop client's way (modules/obsidian-vault.nix).
    element-desktop                         # Matrix client: obsidianai, on the estate's homeserver
    # Office suite (Qt6 VCL → native KDE theming/dialogs). DICPATH is baked into the wrapper
    # because GDM's Wayland session never sources /etc/set-environment, so NIX_PROFILES —
    # which the stock wrapper scans for share/hunspell — is absent from the session env
    # (verified live on-device 2026-07-05: dicts linked, wrapper loop found nothing).
    # LC_CTYPE steers only the PROCESS locale LibreOffice derives the default document
    # language (and its internal number/date formats) from — new docs come up German with
    # spellcheck armed, while the UI stays English (LC_MESSAGES/LANG remain en_US). A user
    # who ever sets Tools → Options → Languages explicitly overrides this via their profile.
    (libreoffice-qt6-fresh.override {
      extraMakeWrapperArgs = [
        "--prefix" "DICPATH" ":"
        "${hunspellDicts.de_DE}/share/hunspell:${hunspellDicts.en_US}/share/hunspell"
        "--set" "LC_CTYPE" "de_DE.UTF-8"
      ];
    })
    hunspell hunspellDicts.de_DE hunspellDicts.en_US # also linked at share/hunspell for KDE/sonnet + CLI
    rustdesk-flutter                        # ad-hoc remote support — Flutter build (Wayland capture); attended + manual (ADR-0016)
    kdePackages.skanpage kdePackages.print-manager # scanning GUI (Kirigami → PDF via SANE) + KDE Printers KCM / print-queue applet (ADR-0017)
    maliit-keyboard kdePackages.qtsensors   # Plasma touch helpers (OSK + accel for auto-rotate)
  ];

  # --- Claude Code: pinned ahead of nixpkgs, NixMain's mechanism re-derived --
  # nixpkgs ships whatever claude-code was current when its tree was last bumped, the store is
  # read-only and the wrapper sets DISABLE_AUTOUPDATER — so the version on this machine is exactly
  # the version in flake.lock, and it moves only when Renovate bumps nixpkgs (ADR-0015): weeks of
  # Anthropic releases at a time (26.05 sat at 2.1.223 when this landed; npm was already at 2.1.278).
  # NixMain has the same problem and answered it in zaneyos `modules/core/overlays.nix`: keep the
  # nixpkgs wrapper — the auto-patchelf, the alsa-lib LD_LIBRARY_PATH, the ripgrep/bubblewrap/socat
  # PATH and the --version install check are the valuable part, none of that changes per release —
  # and override ONLY `version` + `src`. Same mechanism here, re-derived rather than copied
  # (ADR-0001), because the one detail that differs decides whether it builds at all:
  #
  #   NixMain takes claude-code from nixpkgs-unstable, whose wrapper unzstd's a `claude.zst`;
  #   this machine has one nixpkgs pin (26.05), whose wrapper `installBin`s the RAW `claude`.
  #
  # Anthropic publishes both files for every release, so the rule is only "fetch the file the
  # wrapper you are overriding expects" — zaneyos learned the other half of it the hard way when
  # unstable switched under it and the raw binary started failing with "zstd: unsupported format".
  # If a 26.05 bump ever backports that packaging change, this URL gains `.zst` and the hash is
  # re-prefetched; the mismatch fails the build, it never installs a silently wrong Claude.
  #
  # Renovate maintains this pin, the same way it maintains flake.lock (ADR-0015): a custom regex
  # manager reads the CLAUDE_CODE_VERSION marker, asks npm for the newest @anthropic-ai/claude-code
  # and rewrites it — then a post-upgrade task recomputes the digest into the CLAUDE_CODE_SHA256 line
  # in the SAME commit (.github/scripts/claude-code-hash.mjs; node, not nix, because the command runs
  # inside Renovate's own container). The hash is SRI rather than NixMain's nix-base32 for exactly
  # that reason: base64-of-a-sha256 is computable without nix. The marker NAMES stay NixMain's, so the
  # two-line rewrite `zcli update-claude` performs still fits this file. Bumps share the lock bump's
  # whole-Friday window, so the machine keeps ONE weekly update event; a major is hand-merged.
  #
  # checks.claude-code in flake.nix is what makes moving this pin unattended safe at all: `nix flake
  # check` BUILDS this package, so a version bumped without its digest (a failed task, a release with
  # no linux-x64 yet) fails the PR gate instead of the device — the engine check's bargain (ADR-0018),
  # applied to a pin. Renovate merges it on green — again, since 2026-10-05; for nine days before that
  # the PR waited for a hand, to keep an unbuilt rev off this machine's CPU. That job is the engine's
  # now: it asks whether an update is pre-built before it builds anything (ADR-0015 §Revision, ADR-0025).
  # By hand, when Friday is too far away, the first choice is the workflow's `ignore-schedule`
  # dispatch — it performs this same rewrite through the same allowlisted command. Without GitHub:
  #   v=$(curl -fsSL https://registry.npmjs.org/@anthropic-ai/claude-code/latest | jq -r .version)
  #   sed -i "s|version = \"[^\"]*\"; # CLAUDE_CODE_VERSION|version = \"$v\"; # CLAUDE_CODE_VERSION|" configuration.nix
  #   nix shell nixpkgs#nodejs -c node .github/scripts/claude-code-hash.mjs "$v"
  # That last line needs the `nix shell`: there is no `node` on this machine, so the bare `node …` this
  # block used to spell could only ever have run inside Renovate's container, never here.
  # The pin is checked at build time, not on the device: nixpkgs' versionCheckHook runs
  # `claude --version` and fails the build unless the binary self-reports the version below.
  nixpkgs.overlays = [
    (_final: prev: {
      claude-code = prev.claude-code.overrideAttrs (_old: rec {
        version = "2.1.329"; # CLAUDE_CODE_VERSION
        src = prev.fetchurl {
          url = "https://downloads.claude.ai/claude-code-releases/${version}/linux-x64/claude";
          hash = "sha256-MOJyTirssb9dyfMTCQGvtxxfoikFHBkKbXrZr/Y3jW0="; # CLAUDE_CODE_SHA256
        };
      });
    })
  ];

  # --- Claude Code: bypass permission mode, declared rather than clicked ----
  # ~/.claude/settings.json is Claude's OWN file — it rewrites it whenever /config changes, and it
  # appends to settings.local.json every time a permission is granted — so Nix cannot own either
  # without the two fighting over the same path. /etc/claude-code/managed-settings.json is the
  # policy-tier file Claude only ever READS, which makes it the one place this repo can state how
  # Claude behaves and have it survive. Being the policy tier also means user and project settings
  # cannot override it: fine for a single-user tablet, but there is no per-project opt-out.
  #
  # The mode is bypassPermissions: a tool call runs — no prompt, and no classifier. This block
  # declared "auto" first (2026-09-20), for the classifier: a second model that reviews each call
  # and still stops a destructive or security-sensitive one. On an admin station it is aimed at
  # the job. The nine denials in this machine's transcripts (2026-09-27 to 10-04, every one in a
  # manamesh session) read [Remote Shell Writes], [Secret-Store Writes], [Production Reads],
  # [Permission Grant], [Credential Materialization], or give no reason at all — which is a list
  # of what this machine is for (ADR-0022). And the review is a round-trip carrying part of the
  # transcript before a shell command may run, a cost in tokens Daniel found too high. Removing
  # the key would not leave auto, either: from 2.1.283 it is Claude's built-in starting mode, so
  # the alternative has to be declared.
  #
  # What
  # goes is the one guard that did not need Daniel watching. Anthropic documents this mode for
  # isolated environments and says it "offers no protection against prompt injection or
  # unintended actions"; this machine is not isolated, and it holds tokens whose merge is a
  # deploy. A session that is mistaken, or steered by something it read, now runs its command.
  # Little still asks in every mode — an explicit `ask` rule, an rm aimed at a critical path.
  #
  # Only this tier, the user tier or a flag can grant the mode: Claude ignores it from a project's
  # own settings, so a cloned repo cannot hand itself this. The flag is also the opt-out, because
  # it outranks this default — `claude --permission-mode auto` for a session over an unfamiliar
  # repo or untrusted input, or Shift+Tab to leave the mode mid-session. And Claude refuses the
  # mode as root: `sudo claude` exits at once here. Nothing on this machine runs it that way.
  environment.etc."claude-code/managed-settings.json".text = builtins.toJSON {
    permissions.defaultMode = "bypassPermissions";
    # The warning Claude shows once before it enters this mode. Accepting it by hand writes this
    # same key into ~/.claude/settings.json; declared, so a fresh install does not stop at it. The
    # pinned bundle reads it from the user, local, flag and policy tiers — never a project's.
    skipDangerousModePermissionPrompt = true;
    skipAutoPermissionPrompt = true; # entering auto by hand shows no notice: the opt-out stays free
    # Auto-memory writes facts into a per-project store the agent reads back as truth in later
    # sessions. manamesh's working agreements refuse that on purpose — "the repo is the only
    # memory", because a remembered port or subnet outlives the change that moved it — and this
    # machine now runs sessions against that repo (ADR-0022). The key is real in the pinned build —
    # it sits in the bundle next to autoMemoryDirectory, and every bump of this pin re-checks it
    # rather than trusting a version written down here:
    #   grep -ac autoMemoryEnabled "$(dirname "$(readlink -f "$(command -v claude)")")/.claude-wrapped"
    # (the bundle, NOT bin/claude — that one is a 20 KB makeBinaryWrapper ELF and greps as absent).
    # The policy tier is the one place a /config edit cannot undo the key.
    autoMemoryEnabled = false;
    # Idle compaction: a conversation of 200K+ tokens left idle for about 54 minutes is summarised
    # before its one-hour prompt cache expires, so the next message does not re-read all of it.
    # Off by Daniel's call (2026-11-03). This machine's transcripts hold six (2026-10-17 to 11-03,
    # every one in a manamesh session), each fired between turns — so the session had no turn in
    # which to write the handover manamesh asks for before a compaction. What off costs: the first
    # message after an hour away re-reads the whole conversation uncached. `true` would not turn it
    # on (Anthropic's rollout decides that); the key can only refuse it, and from this tier it also
    # hides /config's toggle. Re-checked in the pinned bundle like autoMemoryEnabled above:
    #   grep -ac idleCompaction "$(dirname "$(readlink -f "$(command -v claude)")")/.claude-wrapped"
    idleCompaction = false;
  };

  # Session resuming has no settings key — it is CLI-only (`--continue` takes the most recent
  # conversation in the current directory, `--resume` opens a picker). Deliberately a separate
  # alias rather than a wrapper around `claude` itself, so starting a fresh session stays easy.
  #
  # A resumed conversation does not simply take the declared mode above. One that ended in auto
  # comes back in auto — so every conversation from before the switch to bypass stays there until
  # it is resumed once with `ccr --permission-mode bypassPermissions` (the flag outranks the
  # restore). One that ended in bypass, plan or manual comes back in the declared mode. The alias
  # deliberately carries no mode flag: it would also override a session put in auto on purpose.
  environment.shellAliases.ccr = "claude --continue";

  # Initial install version. Do NOT change after install. Keep in sync with nixpkgs (26.05).
  system.stateVersion = "26.05";
}
