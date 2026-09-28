{
  description = "NixOS configuration for nixsurfer (Microsoft Surface Pro 7+)";

  inputs = {
    # NixOS 26.05 "Yarara" (current stable as of 2026-06). Swap for nixos-unstable
    # or a newer release here; keep system.stateVersion in configuration.nix in sync.
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

    # linux-surface kernel + firmware + quirks. Tracks all releases from master.
    nixos-hardware.url = "github:NixOS/nixos-hardware/master";
    # Its own nixpkgs (a nixos-unstable tarball) feeds only its formatter/packages/checks, never the modules
    # we import, so following ours changes no store path (toplevel drv identical, 2026-09-28). Unfollowed it
    # took the lock node `nixpkgs`, ours became `nixpkgs_2`, and Renovate — which looks a root input up by
    # its name — read nixos-unstable as ours: blind to nixos-26.05 and its release migration (ADR-0015).
    nixos-hardware.inputs.nixpkgs.follows = "nixpkgs";

    disko.url = "github:nix-community/disko";
    disko.inputs.nixpkgs.follows = "nixpkgs";

    # Declarative Flatpak (ADR-0024): which Flathub apps this machine has is a list in
    # modules/flatpak.nix, not something someone clicked once. A pure module flake with no inputs of
    # its own — nothing to `follows`, no second nixpkgs in the lock. `?ref=latest` is upstream's own
    # release branch (the ref NixMain tracks); Renovate's nix manager bumps it with everything else.
    nix-flatpak.url = "github:gmodena/nix-flatpak?ref=latest";
  };

  outputs = { self, nixpkgs, nixos-hardware, disko, nix-flatpak, ... }: let
    enginePkgs = import ./modules/engine-package.nix;
  in {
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

        # The credential store: one LUKS2 file a YubiKey touch opens after login, bind-mounted
        # in place over ~/.ssh, glab's and gh's tokens and the mesh identity. Takes NetBird off boot.
        # See ADR-0022.
        ./modules/credential-store.nix

        # On-demand Nextcloud mount (rclone VFS) for the fleet user.
        ./modules/nextcloud-mount.nix

        # Dolphin as the file manager + a custom KIO thumbnail plugin: no-download server-preview
        # thumbnails on the on-demand mount (the plugin execs the same thumbnailer libfm-qt used).
        # /etc/xdg/dolphinrc disables KIO's file-reading built-ins so the mount is never downloaded.
        # See ADR-0014.
        ./modules/nextcloud-filemanager.nix

        # Declarative Flatpak: the Flathub apps this machine installs (today: the Bambu slicer), and
        # the wiring that keeps a Flathub outage from failing an activation (ADR-0024).
        nix-flatpak.nixosModules.nix-flatpak
        ./modules/flatpak.nix

        # Stamp the running config's git revision so the cheap login-time check can compare
        # `git rev-parse HEAD` (pulled) against `nixos-version --json .configurationRevision`.
        # Dirty/unset → "dirty" (never a 40-hex rev) ⇒ the first login prompts once, then
        # self-corrects from the clean-clone build (ADR-0003).
        ({ self, ... }: {
          system.configurationRevision = self.rev or self.dirtyRev or "dirty";
        })
      ];
    };

    # Engine standalone (ADR-0018): `nix build .#engine` builds ONLY the update scripts — the
    # priv `prepare` verb runs exactly this from the pulled commit, so a changed engine can
    # relaunch itself before the big system build. Built with enginePkgs.defaults BY DESIGN
    # (module option overrides only reach the engine at the following switch); with matching
    # settings + nixpkgs this yields the same store paths as the module's own scripts.
    packages.x86_64-linux.engine = (enginePkgs.mkEngine {
      pkgs = nixpkgs.legacyPackages.x86_64-linux;
      settings = enginePkgs.defaults;
    }).engine;

    # CI gate (ADR-0015): compile-test the custom KIO plugin against each nixpkgs bump, so Renovate's
    # automerge has a real build check (placeholder thumbnailer path — only the C++ compile matters).
    checks.x86_64-linux.kio-nc-thumbnail =
      nixpkgs.legacyPackages.x86_64-linux.kdePackages.callPackage ./kio-nextcloud-thumbnail/package.nix { };

    # CI also BUILDS the engine (shellcheck + flake8 run at build time, ADR-0018) — a Renovate
    # bump that breaks the scripts' toolchain fails the PR gate instead of the device.
    checks.x86_64-linux.engine = self.packages.x86_64-linux.engine;

    # ...and BUILDS the claude-code pin (the overlay in configuration.nix) — which is the thing that
    # lets Renovate automerge its own bumps of that pin: the custom manager rewrites the version
    # marker, a post-upgrade task rewrites the digest, and this check is the only proof the two agree.
    # A stale hash, or a release with no linux-x64 binary yet, fails HERE rather than at the device's
    # next login. Taken from the host's own pkgs on purpose: that set carries both the overlay and
    # allowUnfree, neither of which legacyPackages (used above) has — claude-code's licence is unfree.
    checks.x86_64-linux.claude-code = self.nixosConfigurations.nixsurfer.pkgs.claude-code;
  };
}
