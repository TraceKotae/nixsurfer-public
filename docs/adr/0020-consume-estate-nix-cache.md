# 20. Consume the estate nix cache (ADR-0005's accelerator, activated)

- Status: Accepted
- Date: 2026-07-31
- Deciders: Daniel
- Amends: ADR-0005 (activates its "optional future accelerator"; build-locally is
  otherwise unchanged)

## Context

ADR-0005 chose "build locally on `cache.nixos.org`; pin the Surface kernel" and reserved
exactly one upgrade path: *"if/when the local kernel build becomes annoying, Daniel
stands it up in manamesh (this repo doesn't change) and nixsurfer adds one
`nix.settings.substituters` + trusted-key line."* That trigger has fired — and the
"rare kernel compile" assumption did not survive ADR-0015: the weekly Renovate
`lockFileMaintenance` moves **both** nixpkgs-26.05 (kernel point releases) **and**
nixos-hardware master (linux-surface patches), so the patched Surface kernel — the one
artifact no public cache has — recompiles on-device most weeks: ~2¾–3 h, thermally
throttled, on 8 GB (fleet-logs kernel weeks 2026-06-26 and 2026-07-05, each with a
first-attempt `build-failed`).

manamesh has now stood up the reserved service (manamesh **ADR-0060**): msa2 (16C/32T)
pre-builds this repo's `main`-tip toplevel within ~15 min of every push — the same
clean-clone eval as the engine's, so every drv hash matches — and serves its store as a
**signed** binary cache at `http://nixcache.manamesh.org:5000`, mesh-only
(`srv_acc_nixcache`, this device is a member).

## Decision

Add the promised consumption block to `configuration.nix` — nothing else changes:

- `extra-substituters = [ "http://nixcache.manamesh.org:5000" ]` and
  `extra-trusted-public-keys = [ "nixcache.manamesh.org-1:…" ]` — root's `nix build`
  (the engine's `apply`) substitutes whatever msa2 already built; the cache's priority
  (30 < cache.nixos.org's 40) makes the mesh the first stop.
- `connect-timeout = 5`, `fallback = true`, `narinfo-cache-negative-ttl = 60` — the
  degrade knobs: unreachable cache = fast fall-through; a died-mid-download cache =
  build locally; a just-published path isn't negative-cached for an hour.
- **The engine is untouched.** `apply` already runs a plain `nix build` under the system
  nix.conf; the live progress view simply shows downloads where compiles used to be.
- **Mesh-independence is preserved** (ADR-0003/0008): off the mesh the name NXDOMAINs
  instantly (public DNS holds no estate records) and the build proceeds exactly as
  before. The cache is an *accelerator* — never a dependency, never a gate. A miss
  (builder lag, roaming, msa2 down) is simply the pre-ADR-0020 behavior.
- **Trust delta, stated:** the device now trusts msa2-signed store paths. The signer is
  the estate core whose admin key (`keys/nixmain.pub`) already has root here, so no new
  effective authority — and nothing on this device can *write* to the cache (the
  ADR-0006 read-only-key guardrail is untouched).
- **One-time bootstrap caveat:** nix.conf settings take effect from the *next*
  generation, so the very update that ships this commit would still build kernel-locally.
  For that single apply, an attended, temporary `/root/.config/nix/nix.conf` carrying the
  same substituter+key lines (root is implicitly trusted for its own user config) lets
  the delivering update substitute too; the file is removed right after the switch.
  Recorded here so nobody wonders; never needed again.

## Consequences

- Kernel weeks become ~minutes of mesh download at consent time; the tablet stops
  spending hours at throttle temperatures. Userspace weeks additionally pull generic
  paths at mesh speed when home.
- The freshness line, consent flow, rollback model, keys, and fleet-logs ledger are all
  unchanged. meglaptop can copy this block (its own ADR) once this proves out.
- The estate's `nixcache-build` journal on msa2 now sees a broken bump before the device
  does — informational only, by ADR-0060's never-a-gate invariant.

## Alternatives considered

- **Remote builders (SSH into msa2).** Rejected — ADR-0005's original grounds still
  hold: puts the mesh in the live update path and a build-capable credential on the
  device (breaks the ADR-0006 stolen-laptop guardrail).
- **Only-on-mesh conditional substituter.** No such conditional exists in nix; the
  instant off-mesh NXDOMAIN + `fallback` achieves the same effect for free.
- **Keep building locally.** Rejected — the weekly kernel churn rides security-relevant
  bumps; freezing them (the other way to stop the heat) trades staleness for silicon.
