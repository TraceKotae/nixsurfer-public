"""boot-orchestrator — nixsurfer's login sequence: NixMain's orchestrator over this machine's steps.

The contract and the behaviour are NixMain's boot-orchestrator (zaneyos
docs/adr/0001-boot-orchestrator.md); the steps are this machine's own, re-derived rather than
copied (ADR-0029). It runs at every Plasma login, in the fullscreen terminal the KDE autostart
opens (modules/boot-orchestrator.nix), and by hand from any terminal.

Each step runs in order in THIS terminal, so every child renders its own Rich UI. The orchestrator
holds NO domain logic: each step is a separately runnable program it shells out to, resolved from
the session PATH, and adding a step is one entry in STEPS. Before step 1 it holds SETTLE_SECS — a
countdown under the banner — so the session finishes coming up before anything pokes it.

A step's exit code decides its outcome:
  • 0                  → ok       (cleared)
  • in Step.attention  → flagged  (noteworthy, e.g. updates waiting upstream — NOT a failure; kept)
  • in Step.skipped    → skipped  (the step chose not to act, e.g. no YubiKey, or n at a question —
                                   NOT a failure either; cleared)
  • any other nonzero  → failed   (kept)
A step that `requires` earlier steps runs only if each of them ended ok or flagged; otherwise it is
skipped unrun, and says why — without the credential store there is no Nextcloud password and no
mesh, and a step that needs them could only fail or, worse, report that it found nothing to do.

Steps with an issue (flagged/failed) are KEPT on screen; ok and skipped steps are cleared. So after
each step (and at the end) the screen is REDRAWN to show only the issue steps — at the end you see
just what needs attention, plus the summary. The window closes by itself only if no step has an
issue; otherwise it stays open until Enter. Each run appends one JSON line — every step's exit
code, outcome and seconds — to $XDG_STATE_HOME/boot-orchestrator/runs.jsonl. A run whose update step
reboots the machine leaves none: the reboot ends it before the summary.

To redraw reliably (a tall step scrolls the screen, so we can't wipe just its region), non-interactive
steps run captured and their output is reprinted on each redraw; such a step must print STATIC output
(no Rich Live or spinner). Interactive steps (Step.interactive — the unlock's question and touch, the
update's consent and live build view) run straight on the TTY and are NOT captured, so an issue of
theirs can't be reprinted: from the first one on, the screen is never cleared again in that run, and
what follows prints below it. (NixMain's loop skips the redraw only right after such a step, so the
next clean step's redraw wipes it.) Capture, redraw, the pauses and the settle are TTY-only — a piped
run just prints linearly.

Exit codes: 0 every step ran, ok or flagged · 1 a step failed · 2 none failed, but a step was
skipped. NixMain's contract; the login window does not read it.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

SETTLE_SECS = 3   # held before step 1, a countdown under the banner: the session finishes coming up
VIEW_PAUSE = 3    # seconds a finished step stays on screen before the redraw
CLOSE_PAUSE = 3   # seconds a clean run's summary stays before the window closes
RUN_LOG = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "boot-orchestrator/runs.jsonl"
# Exported to every step: this window is the orchestrator's, held while a step needs attention and
# closed when none does. nixsurfer-update reads it and drops its goodbye countdown, which exists for
# a window that closes the moment it exits.
ORCHESTRATED = "NIXSURFER_ORCHESTRATED"

# outcome → (glyph, colour), shared by the breadcrumb and the summary
OUTCOME = {"ok": ("✓", "green"), "flagged": ("↑", "yellow"), "skip": ("⏭", "grey50"),
           "fail": ("✗", "red")}
ISSUES = ("flagged", "fail")  # kept on screen; any of them keeps the window open


@dataclass
class Step:
    label: str
    argv: list[str]
    desc: str
    icon: str
    accent: str
    attention: tuple = ()      # exit codes meaning "flagged" (kept), not a failure
    skipped: tuple = ()        # exit codes meaning "chose not to act" (cleared), not a failure
    requires: tuple = ()       # labels of earlier steps that must end ok/flagged, else skip this one
    interactive: bool = False  # True → run live on the TTY (no capture): questions, a live view


# Each program is resolved from the session PATH. icon = nerd-font glyph (kitty carries the
# symbols); accent = the Rich colour of that step's breadcrumb and card.
STEPS = [
    # The credential store first (ADR-0022): the mesh, ~/.ssh, glab's and gh's tokens, KWallet and
    # the Nextcloud password live in it. Interactive: with a YubiKey plugged in it asks first (y /
    # Enter unlocks, n continues without; an attempt that did not open it asks again), then for the
    # touch. No key is an ordinary keyless login, never asked about: 2 = the store stays closed, and
    # every step that requires it is skipped. 10 = open, with something around it to look at.
    Step("unlock", ["nixsurfer-unlock", "--ask"],
         "open the credential store with a YubiKey touch — asks first", "", "#87d7d7",
         attention=(10,), skipped=(2,), interactive=True),
    # The consented installer (ADR-0003): what is on main — Renovate's weekly bumps among it
    # (ADR-0015) — offered, asked of the builder when it is not pre-built (ADR-0025), installed on a
    # yes. It requires nothing: it pulls GitHub with a key kept outside the store, so a keyless login
    # still updates (without the mesh the estate cache is out of reach, and it says so). Interactive:
    # the consent, the live build view, the reboot question. 10 = something to look at (updates
    # waiting upstream, a staged kernel, an install waiting for msa2), 11 = the answer was no,
    # 12 = could not check (offline).
    Step("update", ["nixsurfer-update"],
         "install what is on main, once you say yes", "", "#5fafff",
         attention=(10, 12), skipped=(11,), interactive=True),
    # One launcher entry per vault (ADR-0028), so a vault that came or went shows in the launcher.
    # Reads the local tree only.
    Step("vault entries", ["obsidian-vault", "entries"],
         "one launcher entry per Obsidian vault", "", "#a882ff"),
    # The desktop's .Trash-* on the Nextcloud mount, moved into Nextcloud's own Deleted files and
    # ledgered: the engine's reap verb. Requires the store, which holds the app password and starts
    # the mesh the server is on. 10 = something was reaped (kept, so the reclaim is seen).
    Step("reap trash", ["nixsurfer-reap-trash"],
         "purge synced .Trash-* → Nextcloud Deleted files", "", "#af87d7",
         attention=(10,), requires=("unlock",)),
]

console = Console()


def header() -> Panel:
    title = Text("boot-orchestrator", style="bold #5fafff")
    badge = Text(" ● boot ", style="bold black on green")
    return Panel(Group(Align.center(title), Align.center(badge)),
                 box=box.HEAVY, border_style="#5fafff", padding=(1, 2))


def classify(rc: int, st: Step) -> str:
    if rc == 0:
        return "ok"
    if rc in st.attention:
        return "flagged"
    if rc in st.skipped:
        return "skip"
    return "fail"


def breadcrumb(idx: int, results: list) -> Text:
    """One-line tracker: prior steps show their outcome, the current ▶, later ◌."""
    segs = []
    for j, st in enumerate(STEPS, 1):
        if j < idx:
            glyph, style = OUTCOME[results[j - 1][3]]
        elif j == idx:
            glyph, style = "▶", f"bold {st.accent}"
        else:
            glyph, style = "◌", "grey42"
        segs.append(f"[{style}]{glyph} {st.label}[/]")
    return Text.from_markup("   " + "   →   ".join(segs) + f"      [dim]{idx}/{len(STEPS)}[/]")


def card(st: Step) -> Panel:
    return Panel(Text(st.desc, style="dim"),
                 title=f"[bold {st.accent}]{st.icon}  {st.label}[/]", title_align="left",
                 border_style=st.accent, padding=(0, 1), expand=False)


def result_line(st: Step, outcome: str, rc: int | None, dt: float, why: str = "") -> Text:
    if outcome == "ok":
        return Text.from_markup(f"   [green]✓[/] {st.label} [dim]· {dt:.1f}s[/]")
    if outcome == "flagged":
        return Text.from_markup(f"   [yellow]↑ {st.label} · kept on screen[/] [dim]· {dt:.1f}s[/]")
    if outcome == "skip":
        detail = why or f"{dt:.1f}s"
        return Text.from_markup(f"   [grey50]⏭ {st.label} · skipped[/] [dim]· {detail}[/]")
    return Text.from_markup(f"   [red]✗ {st.label} — failed (exit {rc})[/] [dim]· {dt:.1f}s[/]")


def run_live(argv: list[str]) -> int:
    """Run an interactive child sharing this terminal's stdio; return its exit code. A child that
    execs another program (the update's self-bump, ADR-0018) keeps its PID, so this waits for that."""
    try:
        return subprocess.run(argv).returncode
    except FileNotFoundError:
        console.print(f"   [red]not found on PATH: {argv[0]}[/]")
        return 127
    except KeyboardInterrupt:
        return 130


def run_captured(argv: list[str], tick=None) -> tuple[int, str]:
    """Run a non-interactive child, capturing its output (at our width, in colour on a real
    terminal) so it can be reprinted on redraws. Nothing shows live — the caller spins a status
    indicator over the call instead, and `tick` (called about once a second with the seconds so
    far) keeps it counting."""
    env = dict(os.environ, COLUMNS=str(console.size.width), LINES=str(console.size.height))
    if console.is_terminal:
        env["FORCE_COLOR"] = "1"
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, env=env)
    except FileNotFoundError:
        return 127, f"not found on PATH: {argv[0]}\n"
    start = time.monotonic()
    try:
        while True:
            try:
                out, _ = p.communicate(timeout=1)
                return p.returncode, out
            except subprocess.TimeoutExpired:  # still running; communicate() resumes losslessly
                if tick:
                    tick(int(time.monotonic() - start))
    except KeyboardInterrupt:  # like run_live: Ctrl+C fails this step, the sequence goes on
        p.kill()
        p.wait()
        return 130, "interrupted\n"


def write_cap(cap: str) -> None:
    """Emit a captured child's raw output (keeping its own ANSI) in order with the Rich output
    around it."""
    if not cap.strip():
        return
    console.file.flush()
    sys.stdout.write(cap if cap.endswith("\n") else cap + "\n")
    sys.stdout.flush()


def redraw(results: list) -> None:
    """Clear and reprint the banner and only the issue steps that were captured."""
    console.clear()
    console.print(header())
    for st, rc, dt, outcome, cap, _ in results:
        if outcome in ISSUES and cap is not None:
            console.print(card(st))
            write_cap(cap)
            console.print(result_line(st, outcome, rc, dt))


def summary_panel(results: list, wall: float) -> Panel:
    status_text = {"ok": "ok", "flagged": "review", "skip": "skipped", "fail": "failed"}
    t = Table.grid(padding=(0, 2))
    t.add_column(width=1)
    t.add_column()
    t.add_column()
    t.add_column(justify="right")
    for st, _, dt, outcome, _, why in results:
        glyph, color = OUTCOME[outcome]
        status = f"{status_text[outcome]} · {why}" if why else status_text[outcome]
        t.add_row(Text(glyph, style=color), Text(st.label),
                  Text(status, style=color), Text("" if why else f"{dt:.1f}s", style="dim"))
    n_fail = sum(1 for r in results if r[3] == "fail")
    n_flag = sum(1 for r in results if r[3] == "flagged")
    n_skip = sum(1 for r in results if r[3] == "skip")
    skipped = f" [grey50]· ⏭ {n_skip} skipped[/]" if n_skip else ""
    total = f" [dim]· {wall:.1f}s total[/]"  # wall clock, the settle and the pauses included
    if n_fail:
        foot, border = f"[red]✗ {n_fail} step(s) failed[/]{skipped}{total}", "red"
    elif n_flag:
        foot, border = f"[yellow]↑ {n_flag} step(s) to review[/]{skipped}{total}", "yellow"
    elif n_skip:
        foot, border = f"[green]✓ {len(results) - n_skip} ok[/]{skipped}{total}", "green"
    else:
        foot, border = f"[green]✓ all steps ok[/]{total}", "green"
    return Panel(Group(t, Text(""), Text.from_markup(foot)), title="[bold]summary[/]",
                 title_align="left", border_style=border, padding=(0, 1), expand=False)


def log_run(started: datetime, results: list, wall: float) -> None:
    """Append this run to RUN_LOG as one JSON line: every step's exit code, outcome and seconds.
    A run that could not be recorded says so, under the summary."""
    steps = []
    for st, rc, dt, outcome, _, why in results:
        step = {"label": st.label, "rc": rc, "outcome": outcome, "secs": round(dt, 1)}
        if why:
            step["why"] = why
        steps.append(step)
    line = {"started": started.isoformat(timespec="seconds"), "wall": round(wall, 1), "steps": steps}
    try:
        RUN_LOG.parent.mkdir(parents=True, exist_ok=True)
        with RUN_LOG.open("a") as f:
            f.write(json.dumps(line) + "\n")
    except OSError as e:
        console.print(f"   [yellow]↑ this run was not recorded in {RUN_LOG}: {e.strerror}[/]")


def hold() -> None:
    if console.is_terminal:
        try:
            console.input("   [dim]Press Enter to close…[/]")
        except (EOFError, KeyboardInterrupt):
            pass


def settle(seconds: int) -> None:
    """Hold before step 1 so the session finishes coming up, ticking a countdown under the banner.
    TTY-only, like the pauses: a piped run starts at once."""
    if not console.is_terminal:
        return
    with console.status("", spinner="dots") as status:
        for s in range(seconds, 0, -1):
            status.update(f"[cyan]letting the system settle · first step in {s}s…")
            time.sleep(1)


def main() -> int:
    argparse.ArgumentParser(description="nixsurfer's login sequence (ADR-0029): "
                            + " → ".join(st.label for st in STEPS)).parse_args()
    started, t0 = datetime.now(), time.monotonic()
    os.environ[ORCHESTRATED] = "1"  # inherited by every step, live or captured

    console.print(header())
    settle(SETTLE_SECS)
    results: list = []  # (Step, rc, dt, outcome, captured-output-or-None, why-skipped)
    frozen = False      # an interactive step's issue is on screen: from here on, nothing clears it
    n = len(STEPS)
    for i, st in enumerate(STEPS, 1):
        # a requirement that did not end ok/flagged skips the step unrun
        done = {r[0].label: r[3] for r in results}
        unmet = [req for req in st.requires if done.get(req) not in ("ok", "flagged")]
        if unmet:
            why = f"needs {unmet[0]}"
            results.append((st, None, 0.0, "skip", None, why))
            console.print(result_line(st, "skip", None, 0.0, why))
            continue
        console.print(breadcrumb(i, results))
        console.print(card(st))
        start = time.monotonic()
        if st.interactive:
            rc, cap = run_live(st.argv), None
        else:
            with console.status(f"[cyan]running {st.label}…", spinner="dots") as status:
                rc, cap = run_captured(st.argv, lambda s: status.update(f"[cyan]running {st.label}… {s}s"))
            write_cap(cap)
        dt = time.monotonic() - start
        outcome = classify(rc, st)
        results.append((st, rc, dt, outcome, cap, ""))
        console.print(result_line(st, outcome, rc, dt))
        if console.is_terminal:
            time.sleep(VIEW_PAUSE)
            frozen = frozen or (outcome in ISSUES and cap is None)
            if not frozen and i < n:
                redraw(results)

    clean = all(r[3] not in ISSUES for r in results)
    if console.is_terminal and not frozen:
        redraw(results)
    wall = time.monotonic() - t0
    console.print(summary_panel(results, wall))
    log_run(started, results, wall)
    rc = 1 if any(r[3] == "fail" for r in results) else 2 if any(r[3] == "skip" for r in results) else 0
    if clean:
        if console.is_terminal:
            time.sleep(CLOSE_PAUSE)
        return rc
    hold()
    return rc


if __name__ == "__main__":
    sys.exit(main())
