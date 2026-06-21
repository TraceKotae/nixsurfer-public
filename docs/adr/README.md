# Architecture Decision Records — nixsurfer

`nixsurfer` is the NixOS migration of Daniel's Microsoft Surface Pro 7+ (formerly the
Arch box "archsurfer"). It is the **proof-of-concept** for a fleet of laptops "for
unexperienced users on weak hardware, maintained by experienced admins via GitOps —
admins keep full control; maintenance is as simple as possible (beauty through
simplicity)." `meglaptop` (mum's machine) will follow once nixsurfer is proven.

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
| [0002](0002-standalone-per-machine-config-repos.md) | Standalone per-machine config repos | Proposed |
| [0003](0003-login-triggered-local-update-engine.md) | Login-triggered, consented, local update engine | Proposed |
| 0004 | switch-vs-boot + rollback model | Planned |
| 0005 | Build locally on cache.nixos.org; pin the Surface kernel | Planned |
| 0006 | No sops; install-time `--extra-files` bootstrap; two scoped keys | Planned |
| 0007 | Fleet update ledger (shared `fleet-logs` repo) | Planned |
| 0008 | NetBird friend-peer agent (identity owned in manamesh) | Planned |
| 0009 | Surface Pro 7+ hardware enablement | Planned |
| 0010 | Disk layout & install (disko + LUKS + nixos-anywhere) | Planned |
| 0011 | Desktop & locale: GNOME/Wayland, German, zram | Planned |
| 0012 | Secure Boot via lanzaboote + TPM2 unlock (deferred) | Planned |
