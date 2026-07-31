# 15. Automated flake bumps via Renovate (autonomous, PR-gated)

- Status: Proposed
- Date: 2026-06-26
- Deciders: Daniel

## Context

The login update engine (ADR-0003) is a **consumer** of git changes: `check` compares pulled `HEAD` to
the running `configurationRevision`, and `apply` builds the repo's **committed `flake.lock`**
(modules/update-engine.nix). So nixpkgs/security/package updates only arrive as a `flake.lock` bump
committed to the repo. There was **no producer**: `flake.lock` had a single commit (`620a523`, initial
setup) pinning nixpkgs to whatever was current then, with nothing to ever bump it. ADR-0005 *assumed* a
"weekly userspace bump… most weeks touch only cached userspace" but never built the thing that makes it.
Left alone the pin only goes stale — silently, which is the failure mode that hid this until day 5.

manamesh already solves the same problem with **Renovate** (a GitHub Action + `nix` manager) gated by a
`nix flake check`; its gate additionally routes the build to an on-mesh msa2 runner or GitHub. We adopt
that convention (ADR-0001/0002), simplified to **GitHub-hosted only**.

## Decision

- **Producer — self-hosted Renovate** (`.github/workflows/renovate.yml`, `renovate.json`): weekly
  (Friday **mornings**, Berlin — moved from evenings 2026-07-31: the estate cache, manamesh ADR-0060 /
  our ADR-0020, pre-builds every merged tip on msa2, so a morning merge gives msa2 a fixed
  late-morning build slot and a warm cache hours before any login; the update still sits over the
  weekend when Daniel is around to catch a regression), the `nix` manager + `lockFileMaintenance` bump
  `flake.lock` and open a PR. It runs
  under a **GitHub App token** (reusing manamesh's Renovate App), not `GITHUB_TOKEN` — whose PRs don't
  trigger CI, so the gate (and thus automerge) would never fire.
- **Autonomous — Renovate self-merges on green** (`automerge`; runs Friday morning ×2 + a daily safety net): GitHub branch
  protection / platform auto-merge need **Pro on a private repo**, so instead of those, Renovate merges
  the PR itself via API on a later run once `flake check` is green — no admin action. The bump is weekly
  (lockFileMaintenance, **Friday mornings**, Berlin); the second Friday run merges it once green, and the daily run is a safety net.
  The PR + check are the visibility/record. **Major** nixpkgs/nixos-hardware bumps (release migrations —
  stateVersion, kernel; ADR-0005) are held to PR-only.
- **Gate — `nix flake check`** (`.github/workflows/flake-check.yml`, on PRs to `main`): evaluates the
  nixosConfiguration (catches removed/renamed attrs — the common bump breakage) AND builds `checks.*`,
  which we make the custom **KIO thumbnail plugin** (`kio-nextcloud-thumbnail/package.nix`, exposed in
  `flake.nix`) so our one hand-written C++ artifact is compile-tested against each new KF6. No
  full-toplevel build → no Surface-kernel compile on the runner.
- **Visibility (Option B)** — `modules/nixsurfer-update.py` shows a dim freshness line at login:
  `packages N days old (nixpkgs <date>) · auto-refresh weekly · next in M days`, computed from the
  running version. Closes the silent-staleness failure mode.
- **Layered safety**: the CI eval+plugin gate → the device's **atomic build + rollback** (ADR-0004) →
  **login consent** (ADR-0003). The device stays strictly read-only (ADR-0006); the producer lives in GitHub.

## Consequences

- The pin actually stays current; userspace/security updates land within ~a week, autonomously, and the
  user sees freshness at a glance. Most weeks are cached userspace (fast); the kernel stays an occasional,
  consented, on-device compile (ADR-0005).
- A bump that breaks the KIO plugin compile is caught before merge; a rare non-plugin build-only failure
  would automerge then fail on-device (non-destructive — old generation runs — and needs a manual lock fix).
- One-time GitHub setup (outside this repo): **install the Renovate App on nixsurfer + add
  `RENOVATE_APP_ID` (the App's numeric *App ID* — NOT the installation ID in the `/settings/installations/<id>`
  URL) / `RENOVATE_APP_PRIVATE_KEY`** (generate a fresh key on the App page — an App can hold several).
  The App needs **Contents + Pull requests + Workflows: write** (push/merge PRs, edit the workflow SHA
  pins) and **Checks + Commit statuses: read** (so automerge can read the gate's result). Changing an
  App's permissions requires **accepting the update on each installation** before they take effect.
  **No branch protection** — unavailable on a free private repo; the gate is enforced by Renovate's own
  automerge, which waits for `flake check` to be green before merging. Daniel keeps direct-pushing config
  to `main`, unaffected.

## Alternatives considered

- **Hand-rolled `nix flake update` action.** Works, but Renovate is the estate convention (ADR-0001/0002),
  handles grouping / major-holds / a dependency dashboard, and also pins the workflow action SHAs.
- **No automerge (manual merge, as manamesh).** Rejected: Daniel wants autonomous updates; the layered
  safety (gate + atomic build + consent) makes a human merge unnecessary here. Revisit for meglaptop.
- **On-device `nix flake update`.** Rejected: breaks read-only (ADR-0006) and the rev-check (the running
  config would no longer map to a repo commit), and removes vetting.
- **Full toplevel build in CI.** Rejected: the Surface-kernel compile + Plasma closure blow GitHub-runner
  time/disk; the device builds locally anyway (ADR-0005) and is the natural build-gate.
