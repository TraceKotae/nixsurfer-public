# modules/flatpak.nix — the machine's one Flathub app, and the rules that keep Flathub out of the
# update engine's way. The decision is ADR-0024.
#
# Bambu Studio is the whole reason this file exists. nixpkgs HAS the slicer (02.05.00.67) and #49
# declared it that way for a day, but the package is `unfree` — Bambu Studio downloads and dlopens a
# proprietary networking library whose source upstream does not ship — and Hydra never builds unfree,
# so cache.nixos.org has no binary. That made every nixpkgs bump a source build of the slicer AND its
# own wxwidgets 3.1.7: long even on msa2, the estate's strongest machine, and repeated weekly for one
# desktop app. Flathub ships the vendor's build instead (412 MiB down, ~1 GiB installed, on the GNOME
# 50 runtime): no compile, ever. NixMain reached that verdict first (zaneyos modules/core/flatpak.nix)
# and this is its design re-derived (ADR-0001) for a machine whose updates are one consented, atomic,
# roll-back-able event (ADR-0003/0004) — which is the part that needed rethinking, not the app list.
#
# No `xdg.portal` block, unlike NixMain's: plasma6 already enables portals here with the KDE and GTK
# backends (verified on-device — xdg-desktop-portal-kde 6.6.6 + xdg-desktop-portal-gtk), while its
# Hyprland has to declare its own.

{ lib, ... }:

{
  services.flatpak = {
    enable = true;

    # Setting this REPLACES the module default, so Flathub has to be named explicitly.
    remotes = [
      { name = "flathub"; location = "https://dl.flathub.org/repo/flathub.flatpakrepo"; }
    ];

    # The list IS the installed set: an app dropped from here is uninstalled at the next reconcile.
    packages = [
      "com.bambulab.BambuStudio" # Bambu Lab slicer (ADR-0024)
    ];

    # No sandbox overrides. Flathub's manifest already grants BambuStudio `home`, which covers
    # ~/Nextcloud and ~/Downloads — the only places a model arrives on this machine. (NixMain grants
    # it `/mnt` because its models and games live on separate disks; there are none here, one NVMe
    # and everything under /home.) One caveat is flatpak's, not this config's: the sandbox inherits
    # the mounts that existed when it STARTED, so a slicer opened before the on-demand Nextcloud
    # mount comes up sees an empty ~/Nextcloud until it is restarted.

    # Prune runtimes nothing references any more — a GNOME Platform bump otherwise leaves ~1.5 GiB of
    # superseded runtime on a 128 GB disk forever. Safe unattended: flatpak refuses to remove a
    # runtime that an installed app still needs.
    uninstallUnused = true;

    # Narrower than its name suggests, and the distinction matters here: it appends `--or-update` to
    # the install commands when the reconcile unit runs at service start. It does NOT decide whether
    # that unit runs during an activation — its wantedBy does (see below). False keeps the boot-time
    # reconcile to "install what this file declares, touch nothing else"; updating is the engine's
    # job, at the one attended moment this machine has.
    update.onActivation = false;

    # A laptop boots off-network often enough that a first attempt failing is normal, not an
    # incident. Retry, but back off to an hour instead of knocking on Flathub every minute.
    restartOnFailure = {
      enable = true;
      exponentialBackoff = {
        enable = true;
        maxDelay = "1h";
      };
    };
  };

  # --- Flathub is never allowed to run inside an activation -------------------------------------
  # nix-flatpak pulls flatpak-managed-install.service from default.target, so it runs at boot AND
  # mid-`switch-to-configuration` every time the unit's definition changes — which a nixpkgs bump
  # does, because the generated script's store path moves. NixMain wrote that race up as a DNS
  # failure that "fails the whole rebuild" (the resolved/netbird restart makes resolution blink and
  # flatpak exits with curl error 6) and pinned it on update.onActivation; the trigger is actually
  # the unit's wantedBy, which is why that option alone would not have fixed it.
  #
  # Here the same race is worse than a failed rebuild. The engine reads ANY non-zero exit from
  # switch-to-configuration as a failed activation: it rolls the profile back to the previous
  # generation and ledgers `activation-failed_rolledback` (modules/engine-package.nix). An
  # unreachable Flathub would therefore throw away a good system update and put a red line in the
  # fleet log — for a slicer.
  #
  # So the unit keeps its definition and loses its trigger. Nothing wants it; a boot timer starts it
  # three minutes in, when the desktop and the mesh are up and nothing is waiting on it; and the
  # engine starts it again after a successful live activation, where a failure can only be a log
  # line (modules/engine-package.nix, `flatpak_sync`). That is NixMain's division of labour —
  # declarative install here, update from the update command — with the trigger corrected.
  systemd.services.flatpak-managed-install = {
    wantedBy = lib.mkForce [ ];
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
  };

  systemd.timers.flatpak-managed-install = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "3min";
      AccuracySec = "1min";
      Unit = "flatpak-managed-install.service";
    };
  };
}
