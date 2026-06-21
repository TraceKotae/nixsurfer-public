# 7. Fleet update ledger (shared `fleet-logs` repo)

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

We want every update's finished log committed to git — an audit trail + proof-of-life the
admin reads from anywhere — **without** breaking the guardrail that the laptop's config
clone is **read-only** (a compromised/stolen laptop must never be able to alter the source
of truth and propagate bad config to mum).

## Decision

**Split privilege asymmetrically** across two repos:

- **`nixsurfer` (config)** — laptop holds a **read-only** deploy key. It can never push.
  Guardrail intact: no path from a laptop to anyone's config.
- **`fleet-logs` (logs only)** — laptop holds a **write** deploy key scoped to *this repo
  only*. A separate repo, **not a branch**, because GitHub deploy keys aren't
  branch-scoped (a writable key on the config repo could push `main`).

**Ledger layout** — one shared repo, per-host folders:
```
fleet-logs/<host>/<ISO-timestamp>_<outcome>.log
  outcome ∈ updated_genA→genB | uptodate | build-failed | activation-failed_rolledback | reboot-pending
  body: timestamp · host · old→new generation · the full nix log
```
After **every** run (including the up-to-date **heartbeat**, ADR-0003) the root update
step commits + pushes with `logs-key`. Per-host folders + unique timestamps → no
conflicts; pull-rebase-push.

Principle: **read-only where it's dangerous (config), append-only where it's useful (logs).**

## Consequences

- One private `fleet-logs` repo is the whole fleet's dashboard + proof-of-life — browsable
  on GitHub or over the mesh, durable even if a laptop dies mid-update. No msa2, no
  service, no daemon; git history *is* the audit trail.
- Worst case if a laptop is compromised: it can scribble in `fleet-logs` (recoverable from
  history) — **no** path to any config. Optionally protect the logs repo from force-push.
- Logs carry store paths/unit names, never decrypted secrets (no sops — ADR-0006); the
  repo is private anyway.

## Alternatives considered

- **Log to a branch of the config repo.** Rejected: needs a writable config key → breaks
  the guardrail.
- **ntfy / a log service.** Rejected: needs msa2/infra in the loop (against ADR-0003).
  An optional ntfy "ping on failure" can be layered on later, off the critical path.
- **Local-only logs, admin pulls them.** Rejected: needs the laptop online + a collector,
  and isn't durable if the laptop dies.
