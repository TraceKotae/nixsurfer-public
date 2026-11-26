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

    # The on-demand Nextcloud mount, its no-download Dolphin thumbnails and the settings that keep KDE
    # from reading files there — one source for this machine, meglaptop and NixMain (ADR-0026).
    # That source is a private repo this machine cannot fetch while it builds, so a copy is carried in
    # vendor/nextcloud-ondemand/, pinned by commit and content hash; this evaluates to that directory,
    # and refuses to if it was edited here. Bring it up to date with its own update-vendored.
    ncOndemand = import ./vendor/nextcloud-ondemand.nix;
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

        # The login sequence: NixMain's orchestrator contract over this machine's own steps — the
        # unlock, the consented update, the vault entries, the trash reap (ADR-0029).
        ./modules/boot-orchestrator.nix

        # The credential store: one LUKS2 file a YubiKey touch opens after login, bind-mounted
        # in place over ~/.ssh, glab's and gh's tokens and the mesh identity. Takes NetBird off boot.
        # See ADR-0022.
        ./modules/credential-store.nix

        # On-demand Nextcloud mount (rclone VFS) with no-download Dolphin thumbnails: the shared
        # nextcloud-ondemand module, from the pinned copy (ADR-0026). The account is declared in
        # configuration.nix.
        "${ncOndemand}/module.nix"

        # Dolphin as the file manager, and how wide the thumbnail-plugin allowlist is laid (ADR-0019).
        ./modules/nextcloud-filemanager.nix

        # Declarative Flatpak: the Flathub apps this machine installs (today: the Bambu slicer), and
        # the wiring that keeps a Flathub outage from failing an activation (ADR-0024).
        nix-flatpak.nixosModules.nix-flatpak
        ./modules/flatpak.nix

        # Obsidian in vault sessions, as on NixMain: the vaults kept by the Nextcloud desktop
        # client, committed with git, a vault picked in the launcher synced before it opens and
        # committed when Obsidian closes. Its two programs are copies of NixMain's (ADR-0028).
        ./modules/obsidian-vault.nix

        # slots: a Claude session in every checkout of a repo, one kitty tab each, as on NixMain —
        # its slots.py NixMain's file byte for byte; the roots and the store opened first are this
        # machine's (ADR-0030).
        ./modules/slots.nix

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

    # CI gate (ADR-0015): compile-test the KIO thumbnail plugin against each nixpkgs bump, so Renovate's
    # automerge has a real build check. The plugin comes from the pinned nextcloud-ondemand copy
    # (ADR-0026) and is built here with OUR nixpkgs, so this compiles it against the KF6 a bump would
    # bring. Its script tests ride along: the thumbnail helper against a fake server, with the bump's
    # Python and Pillow. Evaluating either also proves the copy still matches its pinned hash.
    checks.x86_64-linux.kio-nc-thumbnail =
      (import "${ncOndemand}/pkgs" { pkgs = nixpkgs.legacyPackages.x86_64-linux; }).kioPluginCompileTest;
    checks.x86_64-linux.nc-ondemand-scripts =
      (import "${ncOndemand}/pkgs" { pkgs = nixpkgs.legacyPackages.x86_64-linux; }).scriptTests;

    # CI also BUILDS the engine (shellcheck + flake8 run at build time, ADR-0018) — a Renovate
    # bump that breaks the scripts' toolchain fails the PR gate instead of the device.
    checks.x86_64-linux.engine = self.packages.x86_64-linux.engine;

    # ...and the vault programs and the unlock, for the same reason (ADR-0028): nc-repo-sync.py and
    # obsidian-vault.py are copies of NixMain's, brought over by hand, and a copy that no longer
    # passes flake8 — or an unlock that does not build — would otherwise first fail on the device.
    checks.x86_64-linux.obsidian-vault = self.nixosConfigurations.nixsurfer.config.system.build.obsidianVault;
    checks.x86_64-linux.nixsurfer-unlock = self.nixosConfigurations.nixsurfer.config.system.build.nixsurferUnlock;
    # ...and the login orchestrator that runs them, with its one step that lives in no package above —
    # the trash reap (ADR-0029): a broken one would first fail at a login, or in the device's build.
    checks.x86_64-linux.boot-orchestrator = self.nixosConfigurations.nixsurfer.config.system.build.bootOrchestrator;
    checks.x86_64-linux.nixsurfer-reap-trash = self.nixosConfigurations.nixsurfer.config.system.build.nixsurferReapTrash;
    # ...and slots (ADR-0030): its slots.py is NixMain's, brought over by hand as the whole file.
    checks.x86_64-linux.slots = self.nixosConfigurations.nixsurfer.config.system.build.slots;

    # ...and BUILDS the claude-code pin (the overlay in configuration.nix) — which is the thing that
    # lets Renovate automerge its own bumps of that pin: the custom manager rewrites the version
    # marker, a post-upgrade task rewrites the digest, and this check is the only proof the two agree.
    # A stale hash, or a release with no linux-x64 binary yet, fails HERE rather than at the device's
    # next login. Taken from the host's own pkgs on purpose: that set carries both the overlay and
    # allowUnfree, neither of which legacyPackages (used above) has — claude-code's licence is unfree.
    checks.x86_64-linux.claude-code = self.nixosConfigurations.nixsurfer.pkgs.claude-code;

    # ...and EVALUATES the whole system. `nix flake check` alone only asks whether the system IS a
    # derivation, which never computes its build plan, and none of the checks above reaches the
    # system's packages: lock maintenance #99 (2026-11-06) moved nixpkgs past the removal of brave,
    # went green, was merged, and every install after it failed on the device with "brave has been
    # removed from nixpkgs" (fleet-logs, 2026-11-08 and 11-10). Forcing the toplevel's drvPath
    # evaluates every derivation the system would build — a throw, a removed attribute, a failed
    # assertion or meta check reds the gate — and builds none of them: the output is that one path,
    # as text, its context discarded so nothing of the system has to be in the store.
    checks.x86_64-linux.system-evaluates = nixpkgs.legacyPackages.x86_64-linux.writeText "nixsurfer-system-drv"
      (builtins.unsafeDiscardStringContext self.nixosConfigurations.nixsurfer.config.system.build.toplevel.drvPath);
  };
}
