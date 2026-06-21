# 6. No sops; install-time `--extra-files` bootstrap; two scoped keys

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

A service-consumer laptop has a tiny *declarative* secret surface — most "secrets" are
either one-time bootstrap or mutable runtime state. The config repo is private. Dragging
manamesh's full sops + YubiKey machinery in for ~one key would violate "beauty through
simplicity," and a bootstrap key can't live in the repo it unlocks anyway.

## Decision

**No sops/agenix.** The few secrets are provisioned **once at install** via
`nixos-anywhere --extra-files` (git-ignored: `extra-files/`, `*.nmconnection`, `*.key`,
`secrets/`):

| Secret | Lands at | Purpose |
|---|---|---|
| Wi-Fi `home.nmconnection` | `/etc/NetworkManager/system-connections/` | first-boot Wi-Fi (no Ethernet) |
| **read-only** config deploy key | `/etc/nixsurfer/deploy-key` | engine's `git pull` (ADR-0003) |
| **write** `fleet-logs` deploy key | `/etc/nixsurfer/logs-key` | ledger push (ADR-0007) |
| daniel password hash | `/etc/nixsurfer/daniel-pw` (`users.users.daniel.hashedPasswordFile`) | GNOME login |

Mutable state, never in any repo: NetBird identity (`/var/lib/netbird`), NetworkManager
connections, the user's own password after first change.

The two deploy keys are **scoped asymmetrically** (the guardrail — ADR-0007): the config
key is **read-only**, the logs key writes **only** the `fleet-logs` repo.

## Consequences

- No encryption tooling, no YubiKey dance to rebuild — the laptop decrypts nothing.
- Every secret is a one-time install input or runtime state; losing the laptop exposes no
  repo secrets (the on-disk keys are read-only-config / logs-only, and the disk is LUKS —
  ADR-0010).
- Re-installing regenerates state; the two deploy keys are re-issued from GitHub.

## Alternatives considered

- **sops-nix (manamesh parity).** Rejected: heavy machinery for ~one key; the bootstrap
  pull key can't be sops'd inside the repo it unlocks (chicken-and-egg) regardless.
- **Commit a hashed password / PSK.** Rejected: even hashes/PSKs stay out of the repo via
  `--extra-files`.
