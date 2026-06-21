# 4. switch-vs-boot + rollback model

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

On consent (ADR-0003) the update activates. It must behave correctly for kernel vs.
userspace changes, and recover by itself for a remote/unexperienced user — without
manamesh's heavyweight health-prober/quarantine loop.

## Decision

The privileged update step (root) does, in order:

1. **Build first (atomic):** `nixos-rebuild build --flake /var/lib/nixsurfer/repo#nixsurfer`.
   A build/eval failure changes nothing → *"Build failed — nothing changed."* (This is also
   why no separate CI gate is needed — ADR-0003.) meglaptop localizes the strings later.
2. **Reboot-required?** Compare `/run/booted-system/{kernel,initrd}` to the freshly built
   toplevel's:
   - **Unchanged (common, userspace-only)** → `nixos-rebuild switch`. If it exits non-zero
     (a unit failed to activate) → roll back to the previous generation → *"Something went
     wrong — I rolled everything back."*
   - **Changed (rare Surface-kernel bump)** → `nixos-rebuild boot`, then *"Reboot now to load
     the new kernel? [Y/n]"* → reboot; the new kernel comes up clean.
3. Record the outcome to the ledger (ADR-0007).

**Bad-boot safety net:** systemd-boot always keeps prior generations in its menu — the
guaranteed manual fallback (admin can walk the user through it, or pick it himself over a
console). Auto-revert on a failed *boot* (boot-counting) is deferred to ADR-0012.

## Consequences

- Activation failures self-heal with one stock command — no bespoke health loop.
- `switch` for userspace = no reboot, best UX; `boot`+reboot only for kernel weeks.
- The one unrecoverable-by-the-user case (a kernel that won't boot) is rare (pinned
  kernel, ADR-0005) and falls back to the generation menu until boot-counting lands.

## Alternatives considered

- **Always `switch`.** Rejected: live-switching a kernel change leaves a running mismatch
  until reboot.
- **Always `boot`+reboot.** Rejected: turns activation failures into silent boot-time
  degradation (no clean non-zero to react to) and forces a reboot every week.
- **manamesh health-check + quarantine + detached transient unit.** Rejected (ADR-0001):
  server-grade complexity unneeded once the user is present and consenting.
