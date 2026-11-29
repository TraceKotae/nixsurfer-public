# Architecture Decision Records — nixsurfer

`nixsurfer` is the NixOS migration of Daniel's Microsoft Surface Pro 7+ (formerly the
Arch box "archsurfer"). It is the **proof-of-concept** for a fleet of laptops "for
unexperienced users on weak hardware, maintained by experienced admins via GitOps —
admins keep full control; maintenance is as simple as possible (beauty through
simplicity)." `meglaptop` (mum's machine) followed on 2026-07-11 and is live — the
pattern held. nixsurfer is no longer its template; the repos diverge freely.

These ADRs use the same **format** as [manamesh](https://github.com/TraceKotae/manamesh)
— but manamesh is a *conventions reference, not a template*: it runs always-on servers,
and its mechanisms are deliberately re-derived here (see ADR-0001). **The ADRs are the
source of truth.**

Conventions: files `NNNN-kebab-title.md`; header `Status` / `Date` / `Deciders`; then
`## Context` / `## Decision` / `## Consequences` / `## Alternatives considered`;
`Proposed → Accepted → Superseded by ADR-NNNN`; Accepted ADRs are immutable (supersede,
never rewrite).

| ADR | Title | Status |
|-----|-------|--------|
| [0001](0001-adopt-manamesh-conventions-not-mechanisms.md) | Adopt manamesh's conventions, not its mechanisms | Proposed |
| [0002](0002-standalone-per-machine-config-repos.md) | Standalone per-machine config repos | Proposed (amended by [0026](0026-nextcloud-mount-from-a-shared-source.md), [0028](0028-obsidian-vault-sessions.md) — two programs are copies of NixMain's) |
| [0003](0003-login-triggered-local-update-engine.md) | Login-triggered, consented, local update engine | Proposed (amended by [0025](0025-the-login-screen-sees-the-whole-pipeline.md), [0029](0029-the-login-is-nixmains-orchestrator.md) — the update is a step of the login orchestrator) |
| [0004](0004-switch-boot-rollback-model.md) | switch-vs-boot + rollback model | Proposed (amended by [0025](0025-the-login-screen-sees-the-whole-pipeline.md) — a changed initrd is not a reboot) |
| [0005](0005-build-locally-pin-surface-kernel.md) | Build locally on cache.nixos.org; pin the Surface kernel | Proposed (amended by [0020](0020-consume-estate-nix-cache.md)) |
| [0006](0006-no-sops-extra-files-bootstrap-two-keys.md) | No sops; install-time `--extra-files` bootstrap; two scoped keys | Proposed (amended by [0022](0022-admin-station-credentials-behind-one-touch.md)) |
| [0007](0007-fleet-update-ledger.md) | Fleet update ledger (shared `fleet-logs` repo) | Proposed (amended by [0021](0021-distilled-build-ledger.md), [0025](0025-the-login-screen-sees-the-whole-pipeline.md)) |
| [0008](0008-netbird-friend-peer-agent.md) | NetBird friend-peer agent (identity owned in manamesh) | Proposed |
| [0009](0009-surface-pro-7-hardware.md) | Surface Pro 7+ hardware enablement | Proposed |
| [0010](0010-disk-layout-and-install.md) | Disk layout & install (disko + nixos-anywhere, no encryption) | Proposed (amended by [0022](0022-admin-station-credentials-behind-one-touch.md), [0028](0028-obsidian-vault-sessions.md) — the vaults are sensitive data on the plain disk) |
| [0011](0011-desktop-and-locale.md) | Desktop & locale: GNOME/Wayland, German, zram | Superseded by [0014](0014-switch-to-kde-plasma-6.md) |
| [0012](0012-secure-boot-tpm2-deferred.md) | Secure Boot via lanzaboote + boot-counting auto-rollback (deferred) | Proposed |
| [0013](0013-file-manager-touch-and-thumbnails.md) | File manager: PCManFM-Qt for touch + no-download thumbnails (patched libfm-qt) | Superseded by [0014](0014-switch-to-kde-plasma-6.md) |
| [0014](0014-switch-to-kde-plasma-6.md) | Switch to KDE Plasma 6 + Dolphin (no-download KIO thumbnailer) | Accepted (amended by [0026](0026-nextcloud-mount-from-a-shared-source.md)) |
| [0015](0015-automated-flake-bumps.md) | Automated flake bumps via Renovate (autonomous, PR-gated) | Proposed (revised 2026-09-26 — build-gated; no longer autonomous · 2026-09-28 — no hourly cap, lock bump first · 2026-09-29 — migrations held whatever the classification; only the lock bump moves flake.lock · 2026-10-05 — the first whole Friday worked and nothing merged or built it; amended by [0025](0025-the-login-screen-sees-the-whole-pipeline.md) · 2026-10-05, evening — Renovate merges again, because the tablet no longer builds unasked; amended by [0026](0026-nextcloud-mount-from-a-shared-source.md)) |
| [0017](0017-printing-and-scanning.md) | Printing & scanning: driverless, network-first | Accepted (amended by [0027](0027-the-printer-through-probepi.md) — the HP by its routed address, not by mDNS) |
| [0018](0018-engine-self-bump.md) | Engine self-bump: update the updater before the system build | Proposed |
| [0019](0019-preview-allowlist-kdeglobals-immutable.md) | Preview allowlist in kdeglobals too, and immutable | Accepted (amended by [0026](0026-nextcloud-mount-from-a-shared-source.md) — the decision stands, its account of the cause does not) |
| [0020](0020-consume-estate-nix-cache.md) | Consume the estate nix cache (ADR-0005's accelerator, activated) | Accepted (amends 0005; amended by [0025](0025-the-login-screen-sees-the-whole-pipeline.md) — the builder is summoned, and the tablet waits for it by default) |
| [0021](0021-distilled-build-ledger.md) | Distil the build feed for the ledger (no raw feed on disk, no nom re-render) | Accepted (amends 0007) |
| [0022](0022-admin-station-credentials-behind-one-touch.md) | nixsurfer becomes an admin station; one YubiKey touch opens its credentials | Accepted (amends [0006](0006-no-sops-extra-files-bootstrap-two-keys.md), [0010](0010-disk-layout-and-install.md); amended by [0028](0028-obsidian-vault-sessions.md) — KWallet lives in the store; [0029](0029-the-login-is-nixmains-orchestrator.md) — the unlock is a step, and asks first with a key in) |
| [0024](0024-bambu-studio-from-flathub.md) | Bambu Studio from Flathub — and Flathub kept out of activations | Accepted (amended by [0025](0025-the-login-screen-sees-the-whole-pipeline.md) — Flatpaks update on both apply paths) |
| [0025](0025-the-login-screen-sees-the-whole-pipeline.md) | The login screen sees the whole pipeline — waiting upstream, pre-built or not, and no silent ending | Proposed (amends [0003](0003-login-triggered-local-update-engine.md), [0004](0004-switch-boot-rollback-model.md), [0007](0007-fleet-update-ledger.md), [0015](0015-automated-flake-bumps.md), [0020](0020-consume-estate-nix-cache.md), [0024](0024-bambu-studio-from-flathub.md); amended by [0029](0029-the-login-is-nixmains-orchestrator.md) — the window holds until Enter, and the user half's exit codes) |
| [0026](0026-nextcloud-mount-from-a-shared-source.md) | The Nextcloud mount and its thumbnails come from a shared source — and what really keeps browsing from downloading | Accepted (amends [0002](0002-standalone-per-machine-config-repos.md), [0014](0014-switch-to-kde-plasma-6.md), [0015](0015-automated-flake-bumps.md), [0019](0019-preview-allowlist-kdeglobals-immutable.md)) |
| [0027](0027-the-printer-through-probepi.md) | The resident printer through probepi — by its routed address, not by mDNS | Accepted (amends [0017](0017-printing-and-scanning.md); revised 2026-11-29 — CUPS keeps the HP's certificate only until it stops, in its private /tmp) |
| [0028](0028-obsidian-vault-sessions.md) | Obsidian vault sessions on nixsurfer — Nextcloud and git in tandem, as on NixMain | Accepted — validated on the device 2026-10-29 (revised 2026-10-29 — one connection, the account's root to `~/NCRepoSync`; the execute bit and Obsidian's layout; 2026-11-04 — Obsidian's code cache goes when its build changes; 2026-11-20 — a version origin had on the way is origin's too; amends [0002](0002-standalone-per-machine-config-repos.md), [0010](0010-disk-layout-and-install.md), [0022](0022-admin-station-credentials-behind-one-touch.md)) |
| [0029](0029-the-login-is-nixmains-orchestrator.md) | The login is NixMain's orchestrator, running this machine's steps | Accepted — not yet run on the device (amends [0003](0003-login-triggered-local-update-engine.md), [0022](0022-admin-station-credentials-behind-one-touch.md), [0025](0025-the-login-screen-sees-the-whole-pipeline.md)) |
| [0030](0030-claude-sessions-in-slots.md) | Claude sessions in slots — NixMain's slots, the same file | Accepted — validated on the device 2026-11-26 (amends [0002](0002-standalone-per-machine-config-repos.md), [0028](0028-obsidian-vault-sessions.md)) |
