# 29. The login is NixMain's orchestrator, running this machine's steps

- Status: Accepted — decided by Daniel 2026-11-10; not yet run on the device
- Date: 2026-11-10
- Deciders: Daniel
- Amends: ADR-0003 (what runs at login), ADR-0022 (the unlock is a step, and asks first when a
  key is plugged in), ADR-0025 (the window holds until Enter instead of 20 s; the user half's
  exit codes)

## Context

NixMain's login runs `boot-orchestrator` (zaneyos ADR 0001): a slim sequencer that runs one
program per step in one window, reads each step's exit code as ok, flagged, skipped or failed,
skips a step whose prerequisite did not end ok, keeps on screen only what needs attention, closes
itself after a clean run, waits for Enter otherwise, and records every run.

nixsurfer's login was two things in a row: `nixsurfer-unlock` as a pre-launch command, whose exit
code was ignored except for a "REFUSED" line, then `exec nixsurfer-update` — one program that
settled for 10 s, waited for the network, reaped the Nextcloud trash, checked, asked, installed,
and closed its window on a 5 s or 20 s countdown whatever had happened. Read on 2026-11-10:

- **Almost every ending was exit 0.** Offline, updates waiting upstream, an update declined, a
  kernel staged, an update not installed because it was not pre-built: all 0. Only a failed check
  or install was 1.
- **Nothing was gated on the store.** With no key the reap still ran, and said nothing: the reaper
  reads its app password from the store, skips an account it cannot read, and totals zero
  (`vendor/nextcloud-ondemand/module.nix`), so "nothing to reap" and "could not look" were the
  same silence.
- **The window's end was a timer, not a state.** A login that needed attention closed after 20 s
  like any other.

Daniel, 2026-11-10: *"The orchestrator contract/behavior of nixmain - but with the steps of
nixsurfer, which differ a lot since nixsurfer receives automatic updates via renovate etc."*

## Decision

1. **`boot-orchestrator` (`modules/boot-orchestrator.{nix,py}`) is the login.** The KDE autostart
   opens it in the fullscreen kitty, after the same 3 s for the Plasma transition. It carries
   NixMain's contract, re-derived rather than copied (Daniel's call, ADR-0001's line): a step is a
   program with an exit-code contract; its `attention` codes are flagged and kept on screen, its
   `skipped` codes are cleared; `requires` skips a step unrun when a prerequisite did not end ok or
   flagged, and says why; captured steps are reprinted on every redraw; the window closes 3 s after
   a clean run and otherwise waits for Enter (Daniel's call); every run is one JSON line in
   `~/.local/state/boot-orchestrator/runs.jsonl`; the exit code is 0 / 1 / 2 as on NixMain. One
   mode: there is no SUPER+X here.

2. **The steps are this machine's own.**
   - **The settle**: 3 s before step 1, a countdown under the banner (Daniel: *"Reduce the settle
     step to 3s - put it at the very beginning, just before the ubikey unlock"*). The update's own
     10 s settle is gone; the network gate inside it is the witness that matters.
   - **unlock** — `nixsurfer-unlock --ask`, interactive. With a YubiKey plugged in it asks first,
     as NixMain's does: y or Enter unlocks, n continues without, and an attempt that did not open
     the store asks again. With none it is skipped without a question, as before: on a tablet the
     key being plugged in is the intent (Daniel's call). 0 open · 10 open, with a note on screen ·
     2 closed (skipped) · 1 refused.
   - **update** — `nixsurfer-update`, interactive: the consented installer, unchanged in what it
     does. It requires nothing, because it pulls GitHub with a key kept outside the store
     (ADR-0003). 0 nothing outstanding · 10 something to look at (waiting upstream, a kernel
     staged, an install that waits for msa2) · 11 declined · 12 could not check · 1 failed; 3
     stays `-y`'s.
   - **vault entries** — `obsidian-vault entries`, captured (ADR-0028), as on NixMain.
   - **reap trash** — `nixsurfer-reap-trash`, captured, requires unlock: the engine's `reap` verb,
     moved out of the update. 10 = something was reaped, kept so it is seen, as NixMain's.

   Not taken: NixMain's sync of every repo at boot (here a vault syncs when it is picked,
   ADR-0028), its manual mode, and the clock, publish, mesh-mode and GPU-screen steps, which are
   NixMain's hardware and workflow.

3. **An interactive step's issue stays on screen to the end.** It cannot be reprinted, so from the
   first one the screen is never cleared again in that run, and what follows prints below it.
   NixMain's loop skips the redraw only right after such a step, so the next clean step's redraw
   wipes it. Measured 2026-11-10 with fake steps on a pseudo-terminal: an update flagged before a
   clean vault-entries step was gone from the end screen of NixMain's orchestrator, and is kept on
   this one.

4. **The update's goodbye countdown runs only outside the orchestrator**, which exports
   `NIXSURFER_ORCHESTRATED` to its steps. A run by hand counts down as before, and so does the one
   install of this change that a self-bumped engine finishes in the old login window (ADR-0018):
   that window closes the moment the engine exits.

5. **A reboot asked for at the update step holds the step until the shutdown ends it** — up to
   120 s, then it says the reboot did not come — so nothing after it starts on a machine that is
   going down.

## Consequences

- **A keyless login says what it skipped:** `reap trash · skipped · needs unlock`, where there was
  silence.
- **The window stays open while something needs you**: updates waiting upstream (a red Renovate PR
  holds every login until it is merged or closed), a staged kernel, an update not yet pre-built,
  offline, a failed step, something reaped. A clean login closes by itself after about as long as
  before: 18 s of fixed waits (the settle, 3 s after each step, 3 s before closing) where there
  were 15 (the settle and the goodbye) — read from the code, not timed on the device.
- **`nixsurfer-update -y` exits differently:** 10 where it said 0 for waiting upstream and a staged
  kernel, 12 for offline. Nothing scripts it: manamesh and zaneyos were read on 2026-11-10, and only
  task logs mention it.
- **`nixsurfer-unlock` exits 10 where it said 0 with a note;** `vault-sync` reads 10 as open.
- **A run that reboots at the update step leaves no line in `runs.jsonl`;** fleet-logs has its
  `reboot-pending` entry.
- **The first login after this lands is still the old window** (ADR-0018's caveat): the generation
  that installs it runs the old login; the orchestrator opens at the login after.
- **The engine's root half is unchanged** — the same store path as before (measured against
  `main`'s lock) — so the self-bump relaunches the user half only.

## Alternatives considered

- **A copy of NixMain's file**, with a machine block, as `nc-repo-sync.py` and `obsidian-vault.py`
  are (ADR-0028). Fixes would port by diff, at the price of a header in zaneyos and two files that
  must move together. Daniel chose to re-derive.
- **Ask at every login, key or not** — NixMain's exactly. With no key the question would hold a
  keyboard-less tablet's login; with a key in it is NixMain's, and that is what was taken.
- **A timed hold for flagged steps**, kinder to a keyboard-less tablet. Daniel chose NixMain's Enter.
- **Keep the 10 s settle inside the update.** It ran in hand runs too, where it was never needed.

## File map

- `modules/boot-orchestrator.py` — the sequencer and `STEPS`; `modules/boot-orchestrator.nix` —
  its packaging and the KDE autostart.
- `modules/nixsurfer-unlock.py` — `--ask`, exit 10.
- `modules/nixsurfer-update.py` — the exit codes, the countdown only outside the orchestrator, no
  settle, no reap.
- `modules/update-engine.nix` — `nixsurfer-reap-trash`; the login wiring left it.
- `modules/credential-store.nix` — no pre-launch; `modules/obsidian-vault.nix` — `vault-sync` takes
  the unlock's 10.
- NixMain: zaneyos `modules/home/boot-orchestrator.{nix,py}`, ADR 0001.
