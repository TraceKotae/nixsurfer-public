# 24. Bambu Studio from Flathub — and Flathub kept out of activations

- Status: Accepted
- Date: 2026-09-20
- Deciders: Daniel

## Context

The admin station needs a slicer for the Bambu printer. PR #49 declared nixpkgs'
`bambu-studio` (02.05.00.67) — one line in `systemPackages`, inside the GitOps model, with
generation rollback for free. It lasted a day.

The package is **unfree** — not over branding: Bambu Studio downloads and dlopens a
proprietary networking library whose source upstream does not ship, which the SFC called an
ongoing AGPLv3 violation. Hydra never builds unfree, so `cache.nixos.org` has no binary, and
the slicer plus its own private `wxwidgets 3.1.7` are a **source build every time anything in
their closure moves** — i.e. most Friday lock bumps (ADR-0015). The estate cache absorbs that
in principle (ADR-0020), and msa2 is the strongest machine in the estate, but "the strongest
machine spends an hour of its Friday compiling a desktop app" is a price Daniel declined
after watching one. A device that pulls ahead of the cache pays it worse: an 8 GB Surface
compiling CGAL and OpenVDB at throttle temperature.

NixMain already runs Bambu Studio as a Flathub Flatpak (zaneyos
`modules/core/flatpak.nix`) — the vendor's own binary, 412 MiB down, no compile anywhere,
ever.

What made this more than a package swap is what Flatpak brings with it on *this* machine.
`nix-flatpak` pulls `flatpak-managed-install.service` from `default.target`, so it runs at
boot **and** in the middle of every `switch-to-configuration` whose unit definition moved —
which a nixpkgs bump does, because the generated script's store path changes. NixMain
documented that race (the systemd-resolved/NetBird restart makes name resolution blink and
flatpak exits with curl error 6) and blamed `update.onActivation`; the actual trigger is the
unit's `wantedBy`, which is why that option alone would not have fixed it. Here the stakes
are higher than a failed rebuild: the engine reads **any** non-zero exit from
`switch-to-configuration` as a failed activation, rolls the profile back to the previous
generation and writes `activation-failed_rolledback` to the fleet ledger
(ADR-0004/0007, `modules/engine-package.nix`). An unreachable Flathub would discard a good
system update — for a slicer.

## Decision

1. **Bambu Studio comes from Flathub**, declared in `modules/flatpak.nix` through
   `nix-flatpak` (new flake input; a pure module flake with no inputs of its own). The
   declared list *is* the installed set, and `uninstallUnused = true` prunes runtimes nothing
   references any more.
2. **Nothing Flathub-shaped runs inside an activation.** `flatpak-managed-install.service`
   keeps its definition and loses its trigger (`wantedBy = mkForce []`). A boot timer starts
   it three minutes in, when the desktop and the mesh are up and nothing waits on it; it
   retries with exponential backoff to an hour, because a laptop that boots off-network is
   normal rather than an incident.
3. **Updating Flatpaks is the engine's job, at the one attended moment this machine has.**
   After a *successful live activation* — and after the ledger is written — the engine
   reconciles the declared set and runs `flatpak update`, where every failure can only be a
   log line (`flatpak_sync` in `modules/engine-package.nix`). This is NixMain's division of
   labour (declare here, update from the update command) with the trigger corrected. A
   kernel-change apply stages and reboots instead; the boot timer covers that path.
4. **No sandbox overrides and no `xdg.portal` block.** Flathub's manifest already grants
   BambuStudio `home`, which covers `~/Nextcloud` and `~/Downloads` — NixMain grants `/mnt`
   because its models live on other disks, and there are none here. plasma6 already enables
   the portals (KDE + GTK backends), which NixMain's Hyprland has to do by hand.

## Consequences

- **The repo no longer describes everything installed.** `main` still decides *which* apps
  exist; the slicer's *version* now comes from Flathub. That is a real, if narrow, weakening
  of ADR-0003's "the admin's whole control surface is what's on `main`", accepted for one
  vendor application and not extended by default — the list in `modules/flatpak.nix` is
  deliberately one line long.
- **No slicer compile, anywhere.** msa2's Friday stays about the system, and an off-mesh
  device is unaffected. The first reconcile downloads ~412 MiB plus the GNOME 50 runtime.
- **Rollback is asymmetric.** Rolling back a generation does not roll back a Flatpak. Bambu
  Studio is not a system component, so this is accepted; a bad app update is undone by hand
  (`flatpak update --commit=`), not by the boot menu.
- **A failure surface the fleet ledger does not see.** `flatpak_sync` logs into the build log
  and the journal, not into the ledger entry (which is written first, on purpose, so a 400 MiB
  download cannot delay or pollute the record of a system update that already succeeded). If
  "is the slicer current?" ever becomes a fleet question, that is the thing to surface.
- Flatpak brings its own daemonless machinery (ostree, the system installation under
  `/var/lib/flatpak`) and a second theming world; a GTK app on a KDE desktop will not match
  Plasma exactly. Judged not worth chasing for one app.

## Alternatives considered

- **nixpkgs `bambu-studio`** (what #49 did). Rejected on build economy alone — the package
  itself is well maintained and already carries the fixes the vendor build needs on NixOS (an
  explicit CA bundle for the plugin's libcurl, WebKit DMA-BUF off so the OAuth callback
  renders). Worth revisiting if a cached build ever exists, or if Bambu ships a networking
  plugin whose source is available.
- **Leaving `nix-flatpak`'s default wiring in place** (unit wanted by `default.target`).
  Rejected: it makes Flathub reachability a precondition for a successful activation, and on
  this machine that costs an unrelated system update and a red line in the fleet ledger.
- **`services.flatpak.update.auto`** (nix-flatpak's own weekly timer). Rejected: an
  unattended updater contradicts the consented model of ADR-0003 — this machine has exactly
  one update moment and it has a human in front of it. The boot timer installs what the repo
  declares; it does not update.
- **Flatpak as the general answer for desktop apps.** Out of scope, and the consequences
  above are the reason: every app moved to Flathub is an app `main` no longer pins.
