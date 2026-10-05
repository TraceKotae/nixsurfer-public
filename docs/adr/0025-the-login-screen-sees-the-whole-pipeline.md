# 25. The login screen sees the whole pipeline — waiting upstream, pre-built or not, and no silent ending

- Status: Proposed
- Date: 2026-10-05
- Deciders: Daniel
- Amends: ADR-0003 (a second question after consent; what `-y` covers), ADR-0004 (a changed
  initrd no longer means a reboot), ADR-0007 (three new outcomes), ADR-0015 (its "a PR that
  waits is visible" premise), ADR-0020 ("never a gate"; how the cache is filled), ADR-0024
  (Flatpaks on both apply paths)

## Context

At the logins of 2026-10-03 and 10-04 this machine's terminal said `✓ already up to date`
beside `packages 6d old`, then `7d old`. Both lines were true and the screen was still wrong:
Friday's lock bump (#63) and claude-code pin (#64) had been open since 2026-10-02 12:40 UTC,
green, and nobody had merged them. Daniel read "the script is broken", and he was right about
the screen.

An update crosses **four stages** between a release and this tablet, and the engine could see
one of them:

| Stage | Who moves it | What this machine saw of it |
|---|---|---|
| opened | Renovate, any time Friday (ADR-0015) | nothing |
| merged to `main` | a hand, since 2026-09-26 — msa2 as the merger is queued in manamesh (`docs/tasks/nixsurfer-build-gates-merge.md`), waiting on a second deploy key | the revision compare — the only stage `check` looked at |
| built by msa2 | whoever **summons** the builder | nothing, until the build row said `linux` |
| installed | a login and a consent (ADR-0003) | everything |

Every stall this pipeline has had lived in a stage the screen could not see: five weeks of a
missed schedule window (2026-08/09), an hourly cap that parked the lock bump (2026-09-26), and
now a bump nobody merged. Each was fixed where it broke. The class was never fixed, and
ADR-0015's own answer to the third one — *"a PR that waits is visible"* — is false at the one
place Daniel looks.

**The third stage was worse than invisible: this repo described it wrongly.** ADR-0020 and
`configuration.nix` said msa2 "pre-builds this repo's main-tip toplevel within ~15 min of every
push". That was true on 2026-07-31. Since 2026-08-18 the estate builder is **summoned, never
polled** (manamesh ADR-0060 §Revision, `docs/runbook-nixcache.md`): GitHub cannot reach the
mesh-only topic that summons it, so after a merge here nothing builds until someone asks or
the one aimed clock fires — Friday 08:37 UTC, which on 2026-10-02 was four hours *before*
Renovate opened anything. Measured 2026-10-05: 27 minutes after #65 merged, msa2's last
nixsurfer build was still the previous tip and its next scheduled start was four days away;
the cache answered 404 for the new system. A hand-merge followed by a login is therefore a
local build — on a kernel week ~3 h at throttle temperature (ADR-0020) — and `apply` found
that out by starting it. An attempt on 2026-09-29, 2 h 41 m after that week's lock bump was
merged by hand, ran for 22 seconds and is not in the ledger at all.

Three smaller holes turned up beside it:

- **A changed initrd counted as a kernel change.** ADR-0004 stages an update for a reboot when
  the kernel *or the initrd* differs from the booted one, expecting that to be "rare" and
  rejecting anything that "forces a reboot every week". But the initrd is rebuilt whenever its
  userspace moves, which a nixpkgs bump does. The update of 2026-10-05 (generation 72) had a
  kernel and a module tree byte-identical to the running ones and was staged anyway: nothing
  activated, `packages 8d old` stayed on the screen, and the claude-code it carried sat one
  reboot away.
- **Flatpaks were updated on one of the two apply paths.** `flatpak_sync` ran after a live
  switch; a kernel-staging apply exited first, and the boot timer that follows it installs but
  never updates (ADR-0024 said that timer "covers that path"; it covers installing). The first
  bump after Flatpak landed (2026-09-29) staged a kernel, and a GNOME runtime published
  2026-10-03 sat until an unrelated live switch two days later.
- **An apply could end without a ledger line — or halfway through an activation.** Measured
  2026-10-05 on `apply`'s own skeleton, with stand-ins for the build and the switch, under a
  signal to its process group. During the build, SIGINT reaches the `interrupted` branch, while
  SIGTERM (a kill, a shutdown) and SIGHUP (the window closed) end the script before any ledger
  call. During the activation all three stop it partway — two of six steps in the test — with
  no rollback and no ledger line. And a user half that dies takes the root half with it at its
  next `log` (SIGPIPE): build finished, nothing activated, nothing recorded.

## Decision

The engine reports every stage from evidence, drives the one stage it safely can, and never
ends without saying how.

1. **Waiting upstream.** `check` fetches the producer's branches (`renovate/*`) on the
   connection it already opens and prints one `PENDING` line for each that would still change
   `main` and touches something this machine installs. "Still change" is asked of the trees
   (`git merge-tree`), not of ancestry, so a squash-merged branch stops counting the moment it
   lands rather than when Renovate prunes it. The screen shows them in a `waiting upstream`
   box with their age, says `up to date with main` instead of `already up to date`, and holds
   the window 20 s instead of 5 when the box is there. Still git only, still no eval
   (ADR-0003).
2. **Pre-built or not, asked before the build instead of discovered by it.** A new root verb
   `plan` runs between consent and install: `nix build --dry-run` on the same attribute `apply`
   builds, then classifies what would be built by nixpkgs' own marking — a derivation with
   `allowSubstitutes = false` or `preferLocalBuild` (a unit file, an `/etc` entry, a buildEnv, a
   fetch) is built here on every update, cache or no cache; anything else is something the
   cache did not have. No real builds ⇒ the install proceeds with one dim line. Otherwise the
   screen names them (kernel first), says why — cache out of reach, or not built — and **asks
   the builder**. What follows turns on one thing, whether a kernel is among the builds.
   Without one, msa2 needs a minute or two, so the screen **waits in place** (up to five
   minutes) and then installs. With one there is nothing to wait for here, and the update is
   offered again at the next login. Building on the tablet stays one keypress away and is never
   what happens by itself. The eval is not paid twice; `apply` finds it in the eval cache.
3. **The tablet may summon the builder.** `defaults.builderPoke` is the mesh-only topic the
   runbook already documents for hand-landed commits; the user half POSTs to it once the user
   has consented to an install that turns out not to be pre-built. No credential — reaching
   the topic is the permission, and a summon builds what is
   on `main`, nothing the tablet supplies. Proven 2026-10-05: a poke from nixsurfer at
   17:29:19 UTC, msa2 building at 17:29:22, built and rooted at 17:31:07.
4. **`-y` installs a pre-built update only.** It consents to an install, not to hours of
   compiling. On a cold cache it summons the builder and waits as the screen does; if the
   update is still not pre-built it installs nothing and exits **3**. `--build-locally` says
   the other thing out loud.
5. **Flatpaks on both apply paths**, still after the ledger, still unable to fail anything.
   What it did is printed (`Flatpaks: 2 updated — …` / `already current` / `update FAILED`) and,
   when a ref moved, ledgered as `flatpaks-updated`.
6. **No silent ending.** During the build a signal is an abort and is recorded: traps turn
   INT/TERM/HUP into an exit, and an exit guard commits `interrupted` (or `aborted`, for an
   exit that is neither a signal nor a verdict) to the ledger clone — locally, published by the
   next run, so a shutdown is not stalled by a push. From `nix-env --set` onward the same
   signals are ignored: **an activation that has started is finished.** SIGPIPE is ignored
   throughout, so the root half outlives the screen it was talking to.
7. **A changed initrd no longer stages a reboot.** The comparison keeps what the *running*
   kernel has to match — the kernel image and its module tree — and drops the initrd, which is
   read once, at boot. An initrd-only update switches live; the new initrd, and any microcode
   riding in it, waits for the next boot, as it does after `nixos-rebuild switch` anywhere.
8. **The repo stops saying "within ~15 min of every push".** README, `configuration.nix` and
   the ADR index say summoned.

## Consequences

- **A bump nobody merged, and a commit nobody built, are both on the screen** — which is what
  ADR-0015's revisions assumed and did not have. This did not decide *who merges*; ADR-0015's
  evening Revision did, the same day, and it is Renovate again. What this ADR contributes to
  that is the reason it became safe: an unbuilt rev on `main` is a wait, not a compile.
- **An update that is not pre-built costs a few minutes' wait — on a kernel week, one login
  of latency — instead of three hours of heat.** Off the mesh there is nobody to ask, and the
  question is only whether to build here.
- **ADR-0020's "never a gate" becomes "never a dependency, and a gate you can walk through".**
  The cache still cannot block an update. By default the tablet now waits for it.
- **`-y` changes for its callers.** An agent that merges and immediately runs
  `nixsurfer-update -y` gets a builder summoned and waited for, then the install — instead of a
  compile it did not ask for. Exit 3 is what is left for a kernel week and for a builder that
  does not answer.
- **The classification names small things too.** A claude-code pin is "1 package would be built
  here" until msa2 has built it — seconds of patchelf, classified the same as a kernel. That is
  why the screen waits for msa2 instead of sending anyone away over it, and why only the kernel
  image's own name decides whether waiting is worth it. The names are shown so a person can
  tell; `--build-locally` is for the caller who already has.
- **The engine knows one estate URL** (`builderPoke`). It is a default like the repo URLs
  beside it, `""` turns it off, and nothing depends on it answering.
- **It first works for the update after the one that ships it** (ADR-0018's caveat): the
  delivering run still has the old `check` and an old root half with no `plan`, and the new
  user half proceeds exactly as before when the verb is missing.
- **Three new ledger outcomes** — `interrupted` (now actually reachable for TERM/HUP),
  `aborted`, `flatpaks-updated` — so "did the slicer update?" and "what happened to that
  attempt?" are answered by `fleet-logs` rather than by SSH and `journalctl`.
- A kernel-staging apply now ends with a Flathub download before the reboot prompt appears.
- **Fewer updates need a reboot, and an update that does not need one is in effect when the
  screen says done.** Weeks that rebuild the module tree, as 2026-09-07 and 09-29 did, still
  stage, correctly.

## Alternatives considered

- **Keep the gate at the merge only** (ADR-0015, Revision 2026-09-26). It protects nothing
  until the merger exists, and it never protects a hand-landed commit or a login off the mesh.
  The two are complements; this is the half that lives in this repo.
- **Restore Renovate's automerge now that the tablet declines to compile.** Not an alternative
  any more: Daniel took it the same evening (ADR-0015, Revision 2026-10-05). It closes the merge
  gap with no new credential anywhere, reverses "msa2 is the only merger" (2026-09-26), and
  puts a rev on `main` before anything has built it. It is also what turned "ask and come
  back" in point 2 into "ask and wait": with automerge the cold cache is every Friday's normal
  case, not a hand-merge's exception.
- **Summon from `check`, before consent**, the moment `main` is ahead. It would save the login
  of latency on most weeks. Rejected for now: it is a network side effect ahead of consent on
  every login of an out-of-date machine, and ADR-0003 keeps that stage read-only.
- **Probe the cache for the toplevel's narinfo instead of classifying a dry-run.** Exact, and
  it needs the same eval — but it answers yes or no, where the dry-run answers "linux".
- **Run `apply` as a transient system unit**, so no terminal can touch it at all. The complete
  version of point 6, and a redesign of the feed the two halves share. The traps cover every
  case measured; this stays the next step if one is ever measured that they do not.
- **nix-flatpak's own update timer.** Still rejected, for ADR-0024's reason: this machine has
  one update moment, and it has a person in front of it.
