# 21. Distil the build feed for the ledger (no raw feed on disk, no nom re-render)

- Status: Accepted — validated in production 2026-08-01 (first entry: gen 50→51)
- Date: 2026-07-31
- Deciders: Daniel
- Amends: ADR-0007 (ledger entries gain a summary header and a size cap; the
  append-only/best-effort contract is unchanged)

## Context

`apply` streamed the build's `internal-json` feed to STDOUT for the live display and
`tee`'d the **whole** feed to `/tmp`, then batch-re-rendered it with `nom --json` just to
produce a plain-text copy for the fleet-logs ledger. The feed is dominated by progress
ticks — one JSON line per progress update, proportional to bytes moved — so the first
cache-era substitution week (2026-07-31, 1573 paths from `nixcache.manamesh.org`)
produced an **11.8 GB** `/tmp` artifact and a **~50-minute single-core nom render** after
the real work had finished, on an 8 GB machine with a 119 GB disk. Cache weeks are now
the normal case, so this is the steady-state cost, not a spike. The ledger body was also
uncapped: fleet-logs is an append-only git repo, and a kernel-compile week `cat`s tens of
thousands of build-log lines into one entry.

## Decision

One pipeline change plus a ledger tweak, both in `engine-package.nix`:

- **Filter inline, never store the raw feed.** The `tee` copy becomes a process
  substitution running a streaming `jq` filter that keeps only `msg` + `start` events at
  level ≤ 3 (errors, warnings, `copying path … from …`, `building ….drv`) and per-drv
  build-log lines (`result` type 101). Progress ticks and level-4 eval spam are dropped.
  The filter writes `.part` and `mv`s into place on EOF; a bounded poll is the only
  synchronization (bash cannot `wait` on a process substitution inside a pipeline).
- **No nom re-render.** The distilled file *is* the ledger copy; `nom` leaves the
  engine's runtime inputs (it stays in `systemPackages` as a user tool).
- **Summary header.** Every apply entry now leads with
  `build-summary: N paths substituted (M from the estate cache), K derivations built
  locally, Ts wall` — the cache-vs-local evidence the nixcache runbook's tracking recipe
  previously grepped out of the rendered log, now first-class.
- **Ledger cap.** `write_ledger` truncates bodies over 3000 lines to head 500 +
  tail 2000 with an omission marker — errors live at the end, so the tail is the
  generous side. Applies to every outcome (build logs, reap logs alike).

## Consequences

- The ~50-minute post-build stall and the multi-GB `/tmp` artifacts are gone; leftover
  tmpfiles are now KB–MB scale.
- Robustness contract kept: `tee -p` ignores a dying filter, the filter's failure
  degrades to a partial (or placeholder) ledger body, and the build verdict remains the
  build's own exit code — the ledger side can never fail an update.
- The `interrupted by the user` detection now greps the distilled log (the message is a
  level-0 `msg` event, which the filter retains).
- Trade-off accepted: a ledger entry is no longer the full nom-rendered transcript.
  Full-fidelity output still exists live in the session; the ledger keeps everything
  diagnostic (errors, build logs up to the cap, the substitution story).

## Validation (in production, 2026-08-01)

The deploying run was itself the first test: `prepare` staged the new engine from the
pulled commit and `apply` handed over to it (ADR-0018), so the merge's own ledger entry
(`20260801T102924Z_updated_50->51`) is already new-machinery output — 73 lines, led by
`build-summary: 0 paths substituted (0 from the estate cache), 14 derivations built
locally, 18s wall`, per-drv build logs kept, no progress ticks. Merge-to-ledger was
~80 s end to end.

Two things that run could not show:

- the steady-state `ENGINE-UNCHANGED` path — the docs-only commit adding this section
  exercises exactly that (the now-current engine runs the whole update itself);
- distillation at scale — the first cache-substitution week (the Friday Renovate train)
  is the real test of the numbers in Context: check that entry's size and that `/tmp`
  stays at KB–MB scale.
