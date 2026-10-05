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

## Revision 2026-09-26 — the window is the whole of Friday, and Renovate stops merging

**What broke.** A bump needed **two clocks to agree**: this workflow's cron (UTC, delivered
best-effort by GitHub) and `renovate.json`'s `schedule` (Berlin, hard). Measured over four
consecutive Fridays, GitHub delivered the `17 6 * * 5` run at **11:17, 11:23, 11:17 and 11:53 UTC** —
5h00m to 5h36m late — against a window that closed at 11:00 UTC and therefore allowed 4h43m. Every
Friday missed by **17 to 53 minutes**. The worst delay observed anywhere was **+12h27m** (2026-08-28).
Nothing reported it: `flake.lock` last moved **2026-08-21**, the `claude-code` pin had **never** moved
since it landed on 2026-09-20, and both sat under *Awaiting Schedule* on the dependency dashboard
while the login line went on promising `auto-refresh weekly · next in Nd`. Five weeks stale, reported
fine at every login.

The sibling repo (`meglaptop`, seeded from this one) was healthy throughout — not by better design but
because its cron sits at 17:17 UTC, where the same measurement shows only +2h20m to +3h13m of delay.
The difference was the queue, not the config.

**What changes.**

- **The window becomes `["* * * * 5"]`** — anytime Friday, Berlin. That is Renovate's own idiom for a
  whole day (`schedule:weekends` is `"* * * * 0,6"`) and the non-deprecated form; the later-text syntax
  this repo used (`"after 7am and before 1pm on friday"`) is deprecated upstream. The first Friday run
  now has **15h43m** of slack instead of 4h43m, and all three Friday runs get an independent chance, so
  GitHub's delivery time can no longer decide whether a week's update happens.
- **Renovate no longer merges** (`automerge: false`, globally — no per-manager split). What reaches
  nixsurfer must be **built** first: a merge is what the login engine delivers, and the estate cache
  (ADR-0020, manamesh ADR-0060) is the only thing keeping a Surface closure off the tablet's own CPU.
  A whole-Friday window makes the merge time unpredictable, which would have made the *un*cached login
  the normal case — the wider window alone would have traded a missed update for a 3h local compile.
- **The build is also the better gate.** msa2 builds `system.build.toplevel`, which contains the KIO
  plugin (`modules/nextcloud-filemanager.nix` puts it in `systemPackages`, and says outright that it is
  the flake's CI check), the engine with its build-time shellcheck/flake8 (ADR-0018) and the
  `claude-code` pin. So the prebuild **subsumes all three `checks.*`**, while `nix flake check` only
  evaluates the config and builds those three. The gate we were merging on was the weaker one.
- **An off-window lever exists**: the workflow gains meglaptop's `ignore-schedule` dispatch input
  (`RENOVATE_FORCE: {"schedule":null}`). Before this, a plain `workflow_dispatch` ran Renovate *still
  bound by the schedule*, so it could not open a held bump at all — the dashboard checkbox was the only
  lever this repo had.
- **The freshness line measures instead of promising.** `RENOVATE_WEEKDAY` is deleted along with
  `· auto-refresh weekly · next in Nd`: that text was computed from a hard-coded weekday, never from
  evidence, and is what made five weeks of nothing look like a cadence. The line now states the age it
  measured, and past `STALE_DAYS` (14 — two missed weeks) stops being dim and names the producer as the
  thing to check. This supersedes the *Visibility (Option B)* bullet above.

**Consequences.** Until msa2 becomes the merger, **every bump is merged by hand** on a green PR. That is
a deliberate gap and the safe direction of it: a PR that waits is visible, an unbuilt closure landing on
a 3h local compile is not. It also reverses this ADR's *"No automerge (manual merge, as manamesh) —
rejected"* alternative, for a reason that did not exist when it was written: the estate cache did not
yet gate anything, so "autonomous" then meant "merged on the weaker gate, then maybe built".
**Next, in manamesh** (not in this repo): msa2 watches the `renovate/*` branch, builds it, and
fast-forwards `main` over a second, write-scoped deploy key — the builder keeps its read-only one.
**msa2 is the only merger, and there is no automatic deadline** (Daniel, 2026-09-26). A deploy key
cannot set a commit status, so Renovate can never see msa2's verdict: a Renovate-side deadline would
merge a rev msa2 *proved* broken. Leaving msa2 alone with the decision keeps the refusal exact — a
build that fails stays unmerged — at the price that a long msa2 outage delays a bump rather than
landing it late automatically. That price is paid in daylight: such a stall shows in three independent
places — the open PR, the builder's sticky-red Gatus tile (`hosts/msa2/nixcache-reporter.nix`, which
alerts by email and ntfy), and this machine's own freshness line going loud at `STALE_DAYS`. The
refusal is a saved build, not a safety property: a broken rev that did reach the device would fail its
build, leave the old generation running and be logged — the case this ADR's Consequences already
describe. `nixcache-renovate-summon` — a clock aimed at an observed merge time, now ~2h40m before
Renovate even starts — is deleted rather than re-aimed, because with a whole-Friday window there is
nothing left to aim at.

## Revision 2026-09-28 — an hourly cap held the bump the window had just freed, and Renovate read the wrong nixpkgs

**What broke.** The whole-Friday window merged on Saturday 2026-09-26 and was exercised within the hour
through its new lever: an `ignore-schedule` dispatch (run `36244299275`, `RENOVATE_FORCE:
{"schedule":null}`). It opened the claude-code pin (#55) and the action bump (#56), and stopped. The
lock bump the lever exists for never started: the dependency dashboard moved it from *Awaiting
Schedule* to **Rate-Limited** (13:12Z, and again at 13:45Z), and an info-level log says nothing.
Renovate's default `prHourlyLimit` is **2 PRs per clock hour**, and Renovate works through
`lockFileMaintenance` **last** — after pin, digest, patch, minor and major — so a run that opens two
other PRs first has spent the hour before it gets there. `force` cleared the schedule; nothing cleared
the cap. A scheduled Friday would usually have squeezed the bump through a later run in another UTC
hour; a dispatch is used exactly when updates have piled up, which is exactly when it could not.

**And Renovate never saw this repo's nixpkgs.** The dashboard's detected dependencies listed `nixpkgs
nixos-unstable`. nixos-hardware declares its own `nixpkgs` (a nixos-unstable tarball, used only for
its formatter, packages and checks); left unfollowed it took the lock node name `nixpkgs` and pushed
ours to `nixpkgs_2`, and Renovate's nix manager looks a root input's node up by the input's name. So it
read nixos-hardware's tarball as ours and never extracted `nixos-26.05` at all. The weekly bump did not
depend on it — `lockFileMaintenance` updates the whole lock — but the release migration the MAJOR
packageRule exists for (26.05 → 26.11; 26.05 is out of support after 2026-12-31) could never have been
raised.

**What changes.**

- **`prHourlyLimit: 0`.** The cap throttles PR floods; a dozen dependencies and no automerge leave it
  nothing to throttle — only the one update that matters to lose.
- **The lock bump sorts first** (`prPriority: 10` on `lockFileMaintenance`), so a limit that bites in
  future defers something else.
- **`nixos-hardware.inputs.nixpkgs.follows = "nixpkgs"`.** No store path changes — with the revision
  stamp held constant the toplevel derivation is identical to the unfollowed one — every locked rev
  stays put, and the lock loses a nixos-unstable tarball every `nix flake update` fetched for nothing.
- The `ignore-schedule` lever now does what the 2026-09-26 Revision said it did.

**Verified before merge, on a GitHub runner rather than the tablet's CPU** (a throwaway push-triggered
workflow on a branch deleted afterwards), with the image production pulls (`renovate:44`, 44.116.1):
`renovate-config-validator --strict` passes; a `--platform=local` lookup of main's flake extracts
`nixpkgs nixos-unstable` — the dashboard's misread, reproduced — and of this change's flake `nixpkgs
nixos-26.05`. Neither proposes any per-input `nix` update, so seeing the real input opens no mid-week
`nixpkgs` PR and the device keeps one weekly update event. The migration PR itself cannot be observed
until a `nixos-26.11` branch exists. **The end-to-end test is the dispatch that opens the held bump**:
the lock PR opens beside whatever else is due, and the dashboard shows no *Rate-Limited* section.

## Revision 2026-09-29 — a migration stays held whatever Renovate calls it, and only the lock bump moves flake.lock

**What was found** — by the audit of meglaptop that carried the 2026-09-28 Revision across (its
ADR-0003). Both points apply here unchanged. The 2026-09-28 fix itself holds in production: the
dashboard now reads `nixpkgs nixos-26.05`.

- **The migration rule held by accident.** It matched `major` only. Renovate classifies a channel move
  against the lock's git rev (`lockedVersion ?? currentVersion` in its lookup), which nixpkgs versioning
  cannot parse, so today every move reads `major` — a lookup of a lock set to `nixos-25.05` offers 25.11
  and 26.05, both as `major`. But the versioning itself reads `nixos-YY.MM` as `[YY, MM]`, and
  Renovate's own `classifyRelease` gives `nixos-26.05 → nixos-26.11` = **minor**.
  renovatebot/renovate#45258 (open, active) replaces `lockedVersion` with `currentDigest` for every root
  input, which makes the channel the comparison: from then on a major-only rule holds every other
  migration only, and its promise — *they stay hand-merged when an automatic merger returns* — fails on
  26.05 → 26.11 itself.
- **#45258 also gives every branch-tracking input a digest update of its own** — nixpkgs,
  nixos-hardware, disko and nix-flatpak, each time its branch moves. The workflow pulls the floating
  `renovate:44` image, so that would arrive with no commit here: near-daily PRs to merge by hand today,
  near-daily update events once msa2 merges.

**What changes.**

- The migration rule covers `major` **and** `minor`.
- Per-input `digest` updates from the nix manager are disabled, so `flake.lock` moves only through the
  weekly lock bump. The action digest pins and the claude-code pin belong to other managers and keep
  updating.

**Verified with Renovate 44.115.7, run on this tablet** — a `--platform=local` lookup takes seconds and
builds nothing: `renovate-config-validator --strict` passes; a lookup of this change extracts `nixpkgs
nixos-26.05` and proposes no nix update. With disko pinned to an old rev, Renovate proposes a real
digest update and the new rule drops its branch (`renovate/disko-digest`: two branches without the rule,
one with it); with the claude-code pin set back to 2.1.280, its patch still gets
`renovate/anthropic-ai-claude-code-2.x`.

**For msa2 as the merger** (manamesh): `automerge` is off globally here, so every PR already reads
*Automerge: Disabled* — this rule changes nothing a merger other than Renovate can see. What keeps a
migration hand-merged under msa2 is msa2 merging only the branches it knows —
`renovate/lock-file-maintenance` and `renovate/anthropic-ai-claude-code-2.x` (a claude-code major opens
on a new branch name, so it stays out too) — never the one a migration opens on
(`renovate/nixpkgs-<YY>.x`).

## Revision 2026-10-05 — the first whole Friday worked, and nothing after it did

**What the window did.** Friday 2026-10-02 was the first scheduled run under the three revisions
above, and the producer did everything they promised: one run at 12:38 UTC opened the lock bump
(#63) and the claude-code pin (#64) forty seconds apart, both green, nothing under *Rate-Limited*.

**What happened next.** Nothing, for three days. Both sat unmerged; this machine logged in on
Saturday and Sunday and reported `already up to date`. The 2026-09-26 Revision called that gap
deliberate and safe because *"a PR that waits is visible"*. It is visible on GitHub. It was not
visible on the login screen, which is the only place the wait was ever going to be noticed, and
the freshness line does not go loud until day 14.

**And the stage after the merge was not what this ADR believed.** The 2026-09-26 Revision says
`nixcache-renovate-summon` "is deleted rather than re-aimed". In manamesh it is still declared
and still fires — Friday 08:37 UTC, on 2026-10-02 four hours before Renovate opened anything —
and it is the *only* thing that builds a nixsurfer commit unasked: the estate builder has been
summon-only since 2026-08-18 and GitHub cannot reach the topic that summons it. So "merged by
hand on a green PR" was never the whole of the hand's job. Merging without also summoning msa2
leaves the tablet to compile whatever the cache lacks, and nothing said so.

**What changes** is not in the producer, and is ADR-0025: the login screen shows what is waiting
upstream, the engine asks whether an install is pre-built before it builds, and the tablet can
summon the builder itself. msa2 as the merger remains the next step, in manamesh, and remains
Daniel's go (the second deploy key). One line of this ADR's workflow comment was also wrong and is
corrected: the daily run never *opens* the claude-code pin off-schedule, but it does move one that
is already open — #64 went 2.1.287 → .288 → .289 while it waited.

## Revision 2026-10-05, evening — Renovate merges again

**Why it stopped, and why that reason is gone.** The 2026-09-26 Revision turned automerge off for
one reason: a whole-Friday window makes the merge time unpredictable, the login after it uncached,
and an uncached login was a ~3 h Surface-kernel compile on the tablet. Holding the merge until msa2
had built the rev was the remedy — msa2 as the merger to come, a hand in the meantime. ADR-0025 took
the hazard away at the other end, the day the gap was noticed: the engine asks whether an update is
pre-built before it builds anything, summons the builder itself, and never starts a kernel compile
unasked. An unbuilt rev on `main` now costs a wait, not three hours of heat, so the merge no longer
has to wait for the build.

**What changes.** `automerge: true` again, globally and on `lockFileMaintenance`, exactly as before
#54. Daniel, 2026-10-05: *"restoring renovate automerge is the easiest thing to do here."*
Unchanged: a migration (nix `major`/`minor`) and a claude-code `major` are opened and left for a
hand; nix `digest` updates stay off; the lock bump goes first (`prPriority`), which now also decides
which PR merges first, because Renovate automerges one branch per run — meglaptop lost 42 h to that
order on 2026-09-25.

**What it costs.** Renovate merges after msa2's one clock (Friday 08:37 UTC), so nothing has built
the bump when the first login meets it — every week, not some weeks: the claude-code pin moves
weekly and is a real build. The engine therefore summons msa2 and, unless a kernel is among the
builds, waits for it in place. msa2 needed 1 m 45 s and 11 s for the two revisions it was asked for
on 2026-10-05, and the tablet hears of it within a minute more (`narinfo-cache-negative-ttl`). A
kernel week is offered again at the next login. A rev that cannot be built now reaches `main` — it
used to stay an open PR — and stays "not pre-built" on the tablet's screen and red on msa2's tile
until it is fixed. It still never reaches the device's CPU unasked.

**This reverses "msa2 is the only merger, and there is no automatic deadline"** (2026-09-26). The
merger stays a queued task in manamesh and would still be the stronger gate: nothing unbuilt on
`main`, and a warm cache at the first login instead of a few minutes' wait. It is no longer what a
weekly update waits for. Re-aiming msa2's Friday clock to follow the merges would remove most of
that wait, and is a one-line change over there.

**Verified.** `renovate-config-validator --strict` (Renovate 44.79.2, from this repo's nixpkgs)
passes for the file as repository config, and a `--platform=local` lookup with the pin set back to
2.1.280 proposes the patch on `renovate/anthropic-ai-claude-code-2.x`. The App merged its own PRs
here until 2026-09-22 (#53) and still does on meglaptop, so nothing on GitHub changes. **Not
verified until it happens:** an automerge under this config. The first is Friday 2026-10-09, or an
`ignore-schedule` dispatch.
