# 12. Secure Boot via lanzaboote + boot-counting auto-rollback (deferred)

- Status: Proposed (deferred)
- Date: 2026-06-21
- Deciders: Daniel

## Context

The Surface reports **Secure Boot in setup-mode** and a **TPM2** is present (ADR-0009), so
Secure Boot via lanzaboote is achievable, and a measured boot would also enable trustworthy
boot-counting auto-rollback (ADR-0004). There is **no LUKS to TPM2-unlock** — the fleet has no
at-rest encryption (ADR-0010) — so the TPM2's role here is only measured-boot, not key release.
These additions carry real complexity and bricking risk on a first remote install.

## Decision

**Defer.** Ship the first install with plain **systemd-boot** — no Secure Boot, no encryption
(ADR-0010). It boots straight to GDM. Once nixsurfer is proven in daily use, optionally add as
a deliberate follow-up:

1. **lanzaboote** (Secure Boot: enroll keys, signed boot) while SB is in setup-mode.
2. Revisit **boot-counting** auto-rollback (ADR-0004) on the now-measured boot.

TPM2-backed LUKS auto-unlock is **not applicable** (there is no LUKS).

## Consequences

- First install is simpler and lower-risk; it boots straight to GDM (no passphrase, no Secure
  Boot) until/unless this lands.
- This work is a clean, isolated follow-up that doesn't change the update engine or repo layout.

## Alternatives considered

- **Do it all up front.** Rejected: stacks secure-boot + boot-counting risk onto the very first
  remote install — exactly when recovery is hardest.
- **Never (plain systemd-boot forever).** Acceptable as an end-state given there's no encryption
  to protect; Secure Boot + boot-counting stay nice-to-haves (signed boot, auto-revert on a
  failed boot), so they're kept as a deferred option rather than rejected outright.
