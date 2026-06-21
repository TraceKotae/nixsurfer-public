# 12. Secure Boot via lanzaboote + TPM2 unlock (deferred)

- Status: Proposed (deferred)
- Date: 2026-06-21
- Deciders: Daniel

## Context

The Surface reports **Secure Boot in setup-mode** and a **TPM2** is present (ADR-0009), so
both Secure Boot (via lanzaboote) and TPM2-backed LUKS auto-unlock (removing the boot
passphrase, ADR-0010) are achievable — and together they'd also enable trustworthy
boot-counting auto-rollback (ADR-0004). But they add real complexity and bricking risk to
a first install.

## Decision

**Defer.** Ship the first install with plain **systemd-boot + a LUKS passphrase**
(ADR-0010). Once nixsurfer is proven in daily use, add as a deliberate follow-up:

1. **lanzaboote** (Secure Boot: enroll keys, signed boot) while SB is in setup-mode.
2. **`systemd-cryptenroll`** TPM2 LUKS unlock, PCR-bound (so the passphrase becomes a
   fallback, not a daily prompt).
3. Revisit **boot-counting** auto-rollback (ADR-0004) on the now-measured boot.

## Consequences

- First install is simpler and lower-risk; a boot passphrase is required until this lands.
- This work is a clean, isolated follow-up that doesn't change the update engine or repo
  layout.

## Alternatives considered

- **Do it all up front.** Rejected: stacks secure-boot + TPM + LUKS + boot-counting risk
  onto the very first remote install — exactly when recovery is hardest.
- **Never.** Rejected: leaving SB off and the passphrase manual is a worse end-state for a
  portable, theft-prone machine.
