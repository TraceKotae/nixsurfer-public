# 5. Build locally on cache.nixos.org; pin the Surface kernel

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

ADR-0003 builds on the laptop. The worry is build time on weak hardware. But `cache.nixos.org`
already prebuilds ~all of nixpkgs — so a weekly update is mostly *downloading*, not
compiling. The one thing not in the public cache is the **linux-surface kernel** (custom
patches via nixos-hardware) and its modules.

## Decision

- **Build locally**, substituting from `cache.nixos.org` for everything it has.
- **Pin the Surface kernel** via `flake.lock`: bump `nixos-hardware`/`nixpkgs` (and thus
  the kernel) **deliberately and rarely**, so a local kernel compile is an occasional,
  consented, visible event — not a weekly one. Most weeks touch only cached userspace.
- Accept the rare kernel compile. On 8 GB RAM it is tight; mitigate with limited build
  parallelism and zram (ADR-0011).
- **Optional future accelerator (NOT built now):** a manamesh-owned "nix cache" *service*
  that nixsurfer consumes as an extra substituter. If/when the local kernel build becomes
  annoying, Daniel stands it up *in manamesh* (this repo doesn't change) and nixsurfer
  adds one `nix.settings.substituters` + trusted-key line — then even the kernel arrives
  prebuilt. Fully decoupled; nixsurfer works standalone without it.

## Consequences

- No build/cache infrastructure to run today — the simplest possible setup (ADR-0003).
- 99% of updates are fast (cache hits); the kernel is the only slow path, and it's rare.
- A clean upgrade path exists (the cache service) without re-architecting anything.

## Alternatives considered

- **msa2 builds + binary cache now.** Rejected as premature infra (and "no msa2 in the
  loop" per Daniel) — kept as the optional accelerator above.
- **Cachix.** Rejected: third-party, against the estate's no-public-footprint stance;
  the self-hosted cache service is the future option if one is ever needed.
