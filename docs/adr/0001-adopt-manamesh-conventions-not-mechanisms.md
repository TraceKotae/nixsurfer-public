# 1. Adopt manamesh's conventions, not its mechanisms

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

nixsurfer lives in the same home estate as `manamesh`, which has a mature way of working
(ADR records, Conventional Commits, PR-per-change, sops, a NetBird mesh). Consistency is
valuable. **But manamesh exists for a different purpose:** always-on x86 servers,
operated by their admin, with a 32-core warm-store builder. Its *mechanisms* — every host
builds its own toplevel, a ~300-line unattended deploy-pull loop with reboot-staging /
quarantine / splay, silent auto-convergence — are wrong for this fleet, whose purpose is
**weak-hardware laptops for unexperienced users, maintained by an admin via GitOps, kept
as simple as possible.** Copying manamesh wholesale was an explicit mis-step to avoid.

## Decision

Adopt manamesh's **conventions**, re-derive its **mechanisms**:

- **Conventions adopted as-is:** ADRs in `docs/adr/NNNN-kebab-title.md` (this format),
  immutable once Accepted; Conventional Commits; PR-per-change; the host-key→age idea
  *if* secrets ever appear (they don't yet — see ADR-0006).
- **Mechanisms re-derived from the laptop purpose** (their own ADRs): the update engine
  (ADR-0003), where builds run (ADR-0005), secrets/keys (ADR-0006), logs (ADR-0007).
- manamesh is treated as a **black-box service provider and a conventions reference**.
  This repo never modifies manamesh; estate-side changes (mesh identity, any future
  build/cache service) are Daniel's to make there.

## Consequences

- Anyone fluent in manamesh reads this repo instantly, without inheriting server-grade
  complexity that a Surface can't carry.
- Each "but manamesh does X" must be re-justified against *this* purpose, not copied.
- nixsurfer's ADRs are numbered independently from 0001.

## Alternatives considered

- **Clone manamesh (add the laptop as a 4th host / port deploy-pull verbatim).** Rejected:
  its always-on-server invariants (local builds on weak hardware, unattended convergence,
  no user consent) violate the laptop purpose and "beauty through simplicity."
- **Greenfield, ignore manamesh entirely.** Rejected: needlessly discards good, familiar
  conventions and the mesh identity the estate already manages.
