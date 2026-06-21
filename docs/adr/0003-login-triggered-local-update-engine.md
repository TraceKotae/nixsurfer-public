# 3. Login-triggered, consented, local update engine

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

The update mechanism must fit the purpose: a user must stay in control of *when* their
machine changes and see legible progress; an **admin** pushes vetted config and wants full
control; the hardware is **weak**; and the whole thing should be as simple as possible.
Unattended daemons (comin, `system.autoUpgrade`, manamesh's deploy-pull) all converge
*silently* — the wrong model. There is deliberately **no central build/cache/runner** in
the loop (ADR-0005): the script is the entire engine.

The user-facing tone is **per-machine**: nixsurfer is Daniel's own machine, so its script
is **English and technical** (full nix output). meglaptop will localize to a **minimal,
non-technical German** later (ADR-0002) — same flow, different strings/verbosity.

## Decision

A **login-triggered, user-consented, local update script** — the only "engine". At every
login a terminal opens and runs (nixsurfer strings shown; English, technical):

```
nixsurfer login → terminal:
1. wait for network-online, max 5 min     "Waiting for network…"
2. git -C /var/lib/nixsurfer/repo pull     "Online. Checking for updates…"
       (read-only deploy key; tracks `main`)
3. CHEAP check — git rev only, NO eval/build:   pulled HEAD  ⟷  system.configurationRevision
       same → "Already up to date."  + heartbeat log (ADR-0007) → exit
       diff → "Update available (<short-rev>). Install now? [Y/n]"
4. on Y: atomic build (the nix eval happens HERE, post-consent) → activate (ADR-0004
         switch/boot + rollback); full nix log shown
5. finished log committed to fleet-logs (ADR-0007); "Done."
```

- **The pre-consent check is a git-rev comparison, never `nix eval`.** A full eval can take
  2–3 min on weak hardware, so it must not gate the prompt. The script compares the pulled
  `HEAD` to the running system's `system.configurationRevision` (the flake sets it from
  `self.rev`); eval+build run only *after* consent, inside the atomic build (ADR-0004).
  This is coarser than a derivation diff — a no-op commit may still prompt, then produce a
  fast cached no-op build — an accepted trade for an instant check.
- **Cadence** = every login; the admin paces updates by when he pushes to `main`. No timer,
  no msa2 trigger.
- **Build is local** (ADR-0005): `cache.nixos.org` supplies ~everything; only the Surface
  kernel ever compiles locally, and rarely (pinned). The slow build only happens after
  consent.
- **Privilege:** prompts run as the user; the privileged update runs via **one passwordless
  wrapper** (`nixsurfer-update`, a NOPASSWD sudoers/polkit rule) so the user never types a
  password (essential for meglaptop; convenient on nixsurfer). A root unit/script does the
  build+activate+rollback and logs to journald; the user script triggers it and shows
  progress.
- **Source of truth:** the private `nixsurfer` repo, pulled **read-only** (ADR-0006). A
  bad/un-buildable commit is caught by the atomic local build (ADR-0004), so no separate CI
  gate is required; an optional cloud `nix eval` check may be added later as cheap
  insurance, but it is not in the loop.

## Consequences

- The user always consents and always sees what's happening — and on nixsurfer that's the
  full technical log; meglaptop gets the same flow with minimal friendly strings.
- The admin's control surface is exactly "what's on `main`" — simple and complete.
- Trade-off: updates only land when the user logs in (fine for a personal laptop); and a
  rare kernel bump means a visible long build after consent (ADR-0005 mitigations).
- The only bespoke code is the thin wrapper; build/switch/rollback are stock
  `nixos-rebuild` (ADR-0004) — the "beauty through simplicity" line.

## Alternatives considered

- **`nix eval` (or `nixos-rebuild dry-build`) as the pre-consent check.** Rejected: 2–3 min
  on weak hardware before the user is even asked. The git-rev compare is instant.
- **comin / `system.autoUpgrade` / deploy-pull (unattended).** Rejected: they never ask the
  user and show no progress — they violate the consent + visibility goal.
- **Central build + binary cache (msa2 builds, laptop pulls).** Rejected for now (ADR-0005):
  cleaner-looking but adds infra Daniel must build/run; local-compile + `cache.nixos.org`
  is simpler and sufficient, with the cache left as an optional future accelerator.
- **Push (deploy-rs/colmena from an admin box).** Rejected: needs the laptop online at push
  time (laptops roam/sleep) and removes user consent.
