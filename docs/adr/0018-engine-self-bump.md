# 18. Engine self-bump: update the updater before the system build

- Status: Proposed
- Date: 2026-07-05
- Deciders: Daniel

## Context

The engine's scripts are baked into the running generation, so an engine fix rides one
update **behind** the commit that ships it: the old engine performs the very update that
delivers the new engine. The first full-week bump (2026-07) made that lag concrete — a
sleep-interruption fix and a progress view could not protect/show the update that
installed them. Deploys are code-only (no live SSH; break-glass excepted), device users
are non-technical, and half of the pattern already exists: activation always runs
`$toplevel/bin/switch-to-configuration` from the NEW build. Only the pre-build half
(consent UX, build driver, inhibitor) lags. Self-updating the updater first is the
standard move elsewhere (apt/dnf upgrade themselves first; `nixos-rebuild` re-execs from
the target tree).

## Decision

A **two-stage, post-consent, fail-open self-bump**; every failure path simply continues
on the current engine (the atomic system build renders the real verdict either way).

- Packaging moves to `modules/engine-package.nix` (`defaults` + `mkEngine`); the module
  and a new standalone flake output `packages.x86_64-linux.engine` build from the same
  file, so matching settings + nixpkgs yield identical derivations. The standalone
  output builds with `defaults` BY DESIGN — option overrides only reach the engine at
  the following switch. CI builds the engine (`checks.x86_64-linux.engine`), so
  shellcheck/flake8 gate Renovate bumps in the PR, not on the device.
- **Stage 1 — `prepare` (new priv verb, post-consent):** if
  `git diff --quiet <running-rev> HEAD -- <the three engine files>` shows no change (or
  the rev is unknown → build to be rescue-biased), print `ENGINE-UNCHANGED` and clear any
  stale staging. Otherwise `nix build "$REPO#engine" --out-link $WORK/engine-next`
  (cheap `legacyPackages` eval, no nixosConfiguration; the out-link doubles as the GC
  root) and print `ENGINE <store-path>`. The UI then execs
  `<path>/bin/nixsurfer-update --resume-apply`, which skips settle/network/check/consent
  and goes straight to the install.
- **Stage 2 — `apply` step-0:** the (old) root wrapper execs
  `$WORK/engine-next/bin/nixsurfer-update-priv apply` when its resolved path differs from
  its own `$0` — a direct root exec, so the exact-argv sudoers pinning stays intact. Path
  equality is the loop guard (the staged engine sees itself and falls through); the link
  is consumed so nothing stale lingers. `NIXSURFER_NO_BUMP=1` skips the hand-over
  (break-glass escape hatch).
- **Cross-version invariant:** step-0 stays FIRST in `apply`, and nothing before it
  writes to stdout — the only window where a newer UI talks to an older priv carries
  stderr log lines only. Exit codes (0/2/1) remain the stable contract.

## Consequences

- Engine fixes take effect in the same run that delivers them; a broken-but-startable
  engine can be repaired by a push, without break-glass.
- The bump cannot rescue a script too broken to reach it (crash at startup) — break-glass
  stays the last resort — and it cannot bootstrap itself: it first works for the update
  *after* the one that ships it.
- Repo-built engine code executes as root after passing the nix build gates but before
  the full system build proves the commit — same single-admin trust model as the switch
  itself (pinned deploy key, `main` only).
- The UI↔priv boundary becomes a (minimal, documented) cross-version interface instead
  of a same-generation pair; the invariant above must hold for every future engine.
- A changed engine costs one extra small build before the big one (it front-loads input
  fetches the system build needs anyway); unchanged-engine weeks skip `prepare`'s build
  entirely via the git gate.

## Alternatives considered

- **Live with the one-cycle lag.** Simplest; rejected after it bit on the first real
  bump week — with code-only ops the lag has no other remedy than break-glass.
- **UI-only bump (no priv hand-over).** Smaller surface, but root-half fixes (sleep
  inhibitor, build streaming) would not apply to the current run — half the coverage for
  most of the complexity.
- **Pre-consent bump.** Would also cover consent-prompt bugs, but does minutes of eval
  before the user agreed to anything — violates ADR-0003's cheap-check rule.
- **Root fallback timer that force-applies after N days.** Rescues even a dead UI, but
  breaks the consent model (ADR-0003) — not worth it for that residual case.
