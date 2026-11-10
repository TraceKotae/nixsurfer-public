"""nixsurfer-update — login-triggered, consented system update (the user-facing half).

The "update" step of the login orchestrator (modules/boot-orchestrator.py, ADR-0029), run as
the user at every Plasma login, and runnable by hand from any terminal. It owns the UX: a
network gate, the consent prompt, the post-consent engine self-bump (a changed engine is built
first and this process execs into the new UI with --resume-apply, ADR-0018), and a live build
view — a packages done/total progress bar plus download/compile stats, parsed from the nix
internal-json feed the wrapper streams on stdout. Every PRIVILEGED step — the git pull with the
read-only deploy key, the engine staging/hand-over, the sleep-inhibited build/activate/
rollback, the fleet-logs ledger — runs in the root wrapper `nixsurfer-update-priv`,
invoked passwordlessly via sudo. (ADR-0003/0004/0018.)

`-y` / `--yes` gives the consent on the command line instead of at the prompt, so a run needs
no terminal and no keypress — an SSH session, or an agent reading the output. It grants
nothing new; what it adds to that path is
the self-bump and a readable result. It never reboots: a staged kernel is reported, because a
reboot ends the caller before it can read the outcome. The login never passes it — consent
there is still the prompt (ADR-0003).

Two things on this screen exist because the update pipeline has stages this machine cannot see
by comparing its revision to main (ADR-0025):
  · "waiting upstream" — updates the producer opened on a branch that nobody merged. Without it
    "up to date" is all this screen can say about them, and said so on 2026-10-03.
  · "not pre-built" — between consent and install, root's `plan` verb reports what the install
    would cost. If the estate cache has not built it, the builder is asked; without a kernel
    among the builds the screen waits the minute or two msa2 needs and then installs, and with
    one it comes back at the next login. What never happens by itself is a three-hour compile
    here. -y installs a pre-built update only (exit 3 otherwise); --build-locally says the other
    thing out loud.

Exit codes — the login orchestrator's contract (ADR-0029; NixMain's, zaneyos ADR 0001), the same
by hand and under -y:
  0   nothing outstanding: up to date with main, or the update installed and live
  10  something to look at: updates waiting upstream, a kernel staged for a reboot, or an update
      not installed because it is not pre-built yet (it is offered again at the next login)
  11  an update was offered and the answer was no
  12  could not check — offline, GitHub out of reach: never passed off as up to date
  3   -y only: nothing installed, because installing would have meant building here
  1   failed: the check, or the install (the previous generation stays active)
Under the orchestrator (NIXSURFER_ORCHESTRATED=1) a run ends at once, because the orchestrator
holds its window while a step needs attention and closes it when none does. Run any other way it
counts down before it exits, as it always has: the login window of a generation from before
ADR-0029 closes the moment it exits, and a self-bumped engine still finishes its install there.

Style mirrors ~/zaneyos/modules/home/nc-repo-sync.py. PATH for sudo/systemctl is injected by
the nix wrapper; the privileged wrapper signals via exit codes (0 ok · 2 reboot-pending · 1 fail).
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import queue
import re
import socket
import subprocess
import sys
import termios
import threading
import time
import tty
import urllib.request

from rich.console import Console, Group
from rich.markup import escape
from rich.panel import Panel
from rich.live import Live
from rich.progress_bar import ProgressBar
from rich.prompt import Confirm
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

PRIV = "/run/current-system/sw/bin/nixsurfer-update-priv"
NET_TIMEOUT = 60  # wait this long for real GitHub reachability, then skip gracefully (offline)
STALE_DAYS = 14  # two missed weekly bumps; past this the freshness line stops being dim (ADR-0015 §Revision)
# Exit codes beside 0 and 1 — the login orchestrator's contract (ADR-0029, see the top):
ATTENTION = 10  # something on this screen to look at: the orchestrator keeps it and holds the window
DECLINED = 11  # an update was offered and the answer was no: a skip, not a failure
UNCHECKED = 12  # could not check (offline): never passed off as up to date
NOT_PREBUILT = 3  # exit code under -y: nothing installed, because installing would have meant building here
WAIT_FOR_BUILDER = 300  # s to wait in place for msa2 after asking it, when no kernel is among the builds
REPLAN_EVERY = 20  # s between two looks at whether it is done
REBOOT_GRACE = 120  # s a requested reboot has to end this process before it says the reboot did not come
# Set by the login orchestrator (modules/boot-orchestrator.py), whose window this run is in: it is held
# while a step needs attention and closed when none does, so a goodbye countdown would only add a wait.
ORCHESTRATED = os.environ.get("NIXSURFER_ORCHESTRATED") == "1"

console = Console()


# ── freshness (Option B / ADR-0015) ─────────────────────────────────────────────
def _nixpkgs_date() -> datetime.date | None:
    """The running system's nixpkgs date, parsed from /etc/os-release's BUILD_ID
    (= the NixOS label, release.YYYYMMDD.shortrev) — i.e. the package set the system is built from.
    (VERSION / VERSION_ID are only "26.05 (Yarara)" / "26.05" — no date; BUILD_ID carries it.)"""
    try:
        for line in open("/etc/os-release"):
            if line.startswith("BUILD_ID="):  # the NixOS label; VERSION/VERSION_ID carry no date
                m = re.search(r"(\d{8})", line.split("=", 1)[1])
                if m:
                    return datetime.datetime.strptime(m.group(1), "%Y%m%d").date()
    except (OSError, ValueError):
        pass
    return None


def freshness_line() -> str | None:
    """A one-liner: how old the running package set is. None if undeterminable.
    'days old' advances until a bump lands and the system rebuilds, then resets — so it reads as
    'days since the last package update'. It states that measurement and nothing else: the version
    before this one also promised "auto-refresh weekly · next in Nd", computed from a hard-coded
    weekday rather than from any evidence, and went on saying it at every login through 36 days of no
    bump at all (ADR-0015 §Revision). Past STALE_DAYS it stops being dim, because by then the thing
    worth looking at is the producer, not this number."""
    d = _nixpkgs_date()
    if d is None:
        return None
    age = (datetime.date.today() - d).days
    if age >= STALE_DAYS:
        return (f"[bold yellow]packages {age}d old (nixpkgs {d.isoformat()}) — the weekly bump has not "
                "landed; what to check is the producer, not this machine[/]")
    return f"[dim]packages {age}d old (nixpkgs {d.isoformat()})[/]"


# ── primitives ────────────────────────────────────────────────────────────────
def box(text, title="nixsurfer", border="cyan") -> Panel:
    body = Text.from_markup(text) if isinstance(text, str) else text  # str → markup; Text/Table pass through
    return Panel(body, title=f"[bold]{title}[/]", title_align="left",
                 border_style=border, padding=(0, 1))


def row_panel(glyph, msg: str, title: str, border: str) -> Panel:
    t = Table.grid(padding=(0, 2))
    t.add_column(width=1)
    t.add_column()
    t.add_row(glyph, Text(msg, style="dim"))
    return Panel(t, title=f"[bold]{title}[/]", title_align="left", border_style=border, padding=(0, 1))


def countdown_bar(seconds: int, title: str, label: str, border: str = "cyan") -> None:
    """A boxed countdown progress bar — the goodbye's."""
    if not console.is_terminal:
        time.sleep(min(seconds, 2))
        return
    with Live(console=console, refresh_per_second=12.5, transient=True) as live:
        for s in range(seconds, 0, -1):
            bar = ProgressBar(total=seconds, completed=seconds - s, width=24, complete_style=border)
            t = Table.grid(padding=(0, 2))
            t.add_column()
            t.add_column()
            t.add_row(bar, Text(f"{s:2d}s  {label}", style="dim"))
            live.update(box(t, title, border))
            time.sleep(1)


def bye(code: int = 0, secs: int = 5) -> None:
    """Exit with `code`. Under the login orchestrator at once: it holds the window from the code.
    Any other way after a goodbye countdown, so the last screen can be read before a window that
    closes with this process goes (see the top)."""
    if not ORCHESTRATED:
        countdown_bar(secs, "goodbye", "closing this window…", border="magenta")
    sys.exit(code)


def priv(*args: str, capture: bool = True):
    """`sudo -n nixsurfer-update-priv <args>`. capture=False inherits the tty (reboot)."""
    cmd = ["sudo", "-n", PRIV, *args]
    if not capture:
        return subprocess.run(cmd).returncode, "", ""
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, p.stdout, p.stderr


def line_confirm(question: str, default: bool) -> bool:
    """The line-prompt fallback. A stdin at EOF answers NO, never the default: nobody is there
    to consent (ADR-0003), and the EOFError it used to die on said less. -y is how a caller
    without a terminal says yes."""
    try:
        return Confirm.ask(question, default=default, console=console)
    except EOFError:
        console.print("no — nothing on stdin to answer with (-y consents up front)", style="yellow")
        return False


def confirm(question: str, default: bool = True) -> bool:
    """Single-keypress y/n — no Enter needed (Enter still accepts the default). Falls back to a
    line prompt when stdin isn't a tty (smoke tests, pipes)."""
    if not console.is_terminal or not sys.stdin.isatty():
        return line_confirm(question, default)
    hint = "[Y/n]" if default else "[y/N]"
    console.print(f"{question} {hint} ", end="", markup=False)
    fd = sys.stdin.fileno()
    try:
        old = termios.tcgetattr(fd)
    except termios.error:
        return line_confirm(question, default)
    try:
        tty.setcbreak(fd)
        while True:
            ch = sys.stdin.read(1)
            if ch in ("y", "Y"):
                ans = True
            elif ch in ("n", "N"):
                ans = False
            elif ch in ("\r", "\n", ""):  # Enter or EOF → default
                ans = default
            else:
                continue
            break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    console.print("yes" if ans else "no", style="bold cyan")
    return ans


# ── stages ────────────────────────────────────────────────────────────────────
# (The boot-settle countdown that stood here is the login orchestrator's now: 3 s, before the unlock —
# ADR-0029. A run by hand never needed it; the network gate below is the witness that matters.)
def reachable(host: str = "github.com", port: int = 22, timeout: float = 4.0) -> bool:
    """REAL connectivity test — can we actually open a TCP connection to GitHub right now?
    (network-online.target latches active at boot and is blind to a later cable pull.)"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_online(timeout: int) -> bool:
    spin = Spinner("dots", style="cyan")
    end = time.monotonic() + timeout
    with Live(console=console, refresh_per_second=12.5, transient=True) as live:
        while time.monotonic() < end:
            if reachable():
                console.print(box(Text("✓ online", style="green"), "network", "green"))
                return True
            left = int(end - time.monotonic())
            live.update(row_panel(spin, f"waiting for the network… ({left}s left)", "network", "cyan"))
            time.sleep(2)
    console.print(box(Text("✗ offline — can't reach GitHub; skipping this check", style="yellow"), "network", "yellow"))
    return False


def _tokens(out: str, key: str) -> list[list[str]]:
    """The TAB-separated fields after `key` on each of the root half's STDOUT lines that start with it."""
    return [f[1:] for f in (ln.split("\t") for ln in out.splitlines()) if f[0] == key]


def check():
    """Returns ('uptodate'|'update'|'offline'|'error', short_rev, subject, pending).
    pending = [(days, subject)]: what the producer has opened on a branch and nobody has merged —
    the root half's PENDING lines (an older root half prints none)."""
    spin = Spinner("dots", style="cyan")
    with Live(row_panel(spin, "checking for updates…", "nixsurfer", "cyan"),
              console=console, refresh_per_second=12.5, transient=True):
        rc, out, err = priv("check")  # blocks; Live's refresh thread animates the spinner
    pending = [(int(f[0]), f[2]) for f in _tokens(out, "PENDING") if len(f) >= 3 and f[0].isdigit()]
    if rc == 0:
        return "uptodate", out.strip().split()[-1] if out.strip() else "", "", pending
    if rc == 10:
        line = next((ln for ln in out.splitlines() if ln.startswith("UPDATE-AVAILABLE")), "")
        f = line.split("\t")
        return "update", (f[1] if len(f) > 1 else "?"), (f[2] if len(f) > 2 else ""), pending
    # Neither up-to-date nor an update → offline, or a genuine error. Re-test connectivity to tell
    # them apart, so a pulled cable shows a friendly "offline" rather than git's scary
    # "make sure you have the correct access rights and the repository exists".
    if not reachable():
        return "offline", "", "", []
    for ln in (err.strip().splitlines()[-3:] if err.strip() else []):
        console.print(f"  [dim]{ln}[/]")
    return "error", "", "", []


def pending_box(pending) -> Panel:
    """What is waiting UPSTREAM of main. This machine installs what is on main and nothing else, so
    an update that was opened and never merged is invisible to the revision compare: on 2026-10-03
    this screen said "already up to date" one day into a lock bump sitting on its branch."""
    n = len(pending)
    rows = Table.grid(padding=(0, 2))
    rows.add_column(justify="right", style="dim")
    rows.add_column()
    for days, subject in pending:
        rows.add_row("today" if days == 0 else f"{days}d", Text(subject))
    head = Text.from_markup(
        f"[bold]{n} update{'s' if n != 1 else ''} waiting on a branch — not on main[/]\n"
        "[dim]this machine installs what is on main, so nothing here arrives until it is merged[/]")
    return Panel(Group(head, rows), title="[bold]waiting upstream[/]", title_align="left",
                 border_style="yellow", padding=(0, 1))


# (The Nextcloud trash reap that stood here is the login orchestrator's "reap trash" step now —
# nixsurfer-reap-trash, modules/update-engine.nix — run only once the store is open. ADR-0029.)
def engine_bump(yes: bool, build_locally: bool) -> None:
    """Self-update, stage 1 (UI half; ADR-0018). Ask root to `prepare`: when the engine
    files changed in the pulled commit, it builds JUST the engine and stages it; we then
    exec into the staged UI with --resume-apply so THIS run continues under the new code
    (the root half swaps itself at apply step-0). Every failure path falls through to the
    current engine — the full system build renders the real verdict either way. --yes and
    --build-locally ride along, so the relaunched UI never asks what this run already answered."""
    spin = Spinner("dots", style="cyan")
    with Live(row_panel(spin, "preparing the update engine… (a changed engine builds first — a few minutes)",
                        "nixsurfer", "cyan"),
              console=console, refresh_per_second=12.5, transient=True):
        rc, out, _ = priv("prepare")
    if rc != 0:
        console.print("  [dim]engine prepare failed — continuing with the current engine[/]")
        return
    line = next((ln for ln in out.splitlines() if ln.startswith("ENGINE ")), "")
    if not line:
        return  # ENGINE-UNCHANGED → the running engine is already current
    exe = line.split(None, 1)[1].strip() + "/bin/nixsurfer-update"
    if not os.access(exe, os.X_OK):
        console.print("  [dim]staged engine looks incomplete — continuing with the current engine[/]")
        return
    console.print(box("the update engine itself changed — relaunching into the new version…",
                      "nixsurfer", "cyan"))
    try:
        os.execv(exe, [exe, "--resume-apply", *(["--yes"] if yes else []),
                       *(["--build-locally"] if build_locally else [])])
    except OSError as exc:
        console.print(Text(f"  engine relaunch failed ({exc}) — continuing with the current engine", style="dim"))


# ── pre-built? (between consent and install) ──────────────────────────────────
def _plan_once():
    """One call of root's `plan` verb, parsed. None when it cannot say (an older root half without
    the verb, an eval that fails)."""
    rc, out, _ = priv("plan")
    counts = _tokens(out, "PLAN")
    if rc != 0 or not counts or len(counts[0]) < 3 or not all(c.isdigit() for c in counts[0][:3]):
        return None
    fetch, local, real = (int(c) for c in counts[0][:3])
    return {"fetch": fetch, "local": local, "real": real,
            "names": [f[0] for f in _tokens(out, "REAL") if f],
            "down": [f[0] for f in _tokens(out, "CACHE") if len(f) >= 2 and f[1] != "up"],
            "poke": next((f[0] for f in _tokens(out, "POKE") if f), "")}


def plan():
    """What installing the pulled commit would cost this machine — an eval and a dry-run against the
    substituters, no build. On None the install proceeds and renders the real verdict itself."""
    spin = Spinner("dots", style="cyan")
    with Live(row_panel(spin, "working out what this update needs… (evaluating — a minute or two here)",
                        "nixsurfer", "cyan"),
              console=console, refresh_per_second=12.5, transient=True):
        return _plan_once()


def summon(url: str) -> bool:
    """Ask the estate builder to build what is on main: one POST to a mesh-only topic (manamesh
    docs/runbook-nixcache.md, "the poke"). No credential — reaching the topic is the permission."""
    try:
        req = urllib.request.Request(url, data=f"{socket.gethostname()}: update not pre-built".encode(),
                                     method="POST")
        with urllib.request.urlopen(req, timeout=8) as resp:
            return 200 <= resp.status < 300
    except (OSError, ValueError):
        return False


def wait_for_builder():
    """After asking: re-run `plan` until nothing real is left to build, or WAIT_FOR_BUILDER has
    passed. Returns the last plan it got (None if it got none). This machine learns that msa2 is done
    from the substituters themselves, and it remembers a miss for 60 s (narinfo-cache-negative-ttl),
    so the news can be a minute old — which is why the cap is minutes, not the seconds msa2 needs."""
    spin = Spinner("dots", style="cyan")
    t0 = time.monotonic()
    last = None
    with Live(console=console, refresh_per_second=8, transient=True) as live:
        while True:
            left = WAIT_FOR_BUILDER - (time.monotonic() - t0)
            if left <= 0:
                return last
            pause_until = time.monotonic() + min(REPLAN_EVERY, left)
            while time.monotonic() < pause_until:
                live.update(row_panel(spin, f"waiting for msa2 to build it… {_dur(time.monotonic() - t0)} "
                                            f"(up to {_dur(WAIT_FOR_BUILDER)})", "nixsurfer", "cyan"))
                time.sleep(0.25)
            p = _plan_once()
            if p is not None:
                last = p
                if p["real"] == 0:
                    return p


def preflight(yes: bool, build_locally: bool) -> None:
    """Is this update pre-built? Returns to let the install run, or exits. (ADR-0025.)

    The estate cache is what keeps a Surface-kernel week from being ~3 h of compiling on this tablet
    (ADR-0020), and msa2 fills it only when asked. So a commit can reach main with nothing built —
    since Renovate merges again (ADR-0015, Revision 2026-10-05), that is every Friday's bump — and
    until this existed, the way to find out was to consent and watch the build row say linux.

    Now the cost is stated first and the builder is asked. What happens next depends on one thing:
    whether a kernel is among the builds. Without one msa2 needs a minute or two (11 s and 1 m 45 s
    on 2026-10-05), so the screen waits and then installs — the claude-code pin moves every week
    and is "not pre-built" every week, and sending someone away over it would be this screen
    failing to install an update all over again. With a kernel there is nothing to wait for here;
    it comes back at the next login. Building on this machine stays one keypress, or one flag, away,
    and is never what happens by itself."""
    p = plan()
    if p is None:
        return
    if p["real"] == 0:
        console.print(f"  [dim]pre-built — {p['fetch']} to download · {p['local']} small local builds · "
                      "nothing to compile[/]")
        return
    names = ", ".join(p["names"][:6]) + (f"  (+{p['real'] - 6} more)" if p["real"] > 6 else "")
    why = ("the estate cache is out of reach — the mesh is down, or the credential store is closed"
           if p["down"] else
           "the estate cache has not built this revision — msa2 builds when it is asked")
    console.print(box(f"[bold]not pre-built[/] — {p['real']} package{'s' if p['real'] != 1 else ''} would be "
                      f"BUILT on this machine\n[dim]{escape(names)}[/]\n{why}", "nixsurfer", "yellow"))
    if build_locally:
        console.print("  building here anyway [dim](--build-locally)[/]")
        return
    kernel = any(re.fullmatch(r"linux-\d[^-]*", n) for n in p["names"])  # the image itself, not its config or initrd
    asked = bool(p["poke"]) and not p["down"] and summon(p["poke"])
    if asked and not kernel:
        console.print(f"  asked msa2 to build it — waiting here, up to {_dur(WAIT_FOR_BUILDER)} "
                      "[dim](without a kernel it needs a minute or two)[/]")
        t0 = time.monotonic()
        q = wait_for_builder()
        if q is not None and q["real"] == 0:
            console.print(f"  [green]pre-built now[/] [dim]— after {_dur(time.monotonic() - t0)} · "
                          f"{q['fetch']} to download · {q['local']} small local builds[/]")
            return
    if asked and kernel:
        state = "msa2 has been asked to build it. A kernel takes it a while, so this does not wait"
    elif asked:
        state = "msa2 has been asked and has not finished yet"
    elif p["down"]:
        state = "there is nobody to ask while the estate cache is out of reach"
    elif p["poke"]:
        state = "the builder did not answer"
    else:
        state = "no builder is configured to ask"
    if yes:
        # -y consented to installing an update — not to hours of compiling at throttle temperature.
        console.print(box(f"{state}.\nNothing installed: -y installs a pre-built update and starts no build here.\n"
                          "[dim]re-run once the cache has it, or add --build-locally to build on this machine[/]",
                          "nixsurfer", "yellow"))
        bye(NOT_PREBUILT)
    console.print(box(f"{state}.\nIt'll be offered again next login"
                      + (" [dim](or run nixsurfer-update once msa2 is done)[/]" if asked else ""),
                      "nixsurfer", "cyan" if asked else "yellow"))
    if confirm("  Build it here instead?", default=False):
        return
    bye(ATTENTION)  # consented, not installed: worth the window staying open


# ── build progress (apply) ───────────────────────────────────────────────────
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")  # nix pre-renders colors into json msgs; strip for clean display


def _pkg_name(drv: str) -> str:
    """/nix/store/<hash>-name-1.2.drv → name-1.2 (best-effort, display only)."""
    base = drv.rsplit("/", 1)[-1]
    if len(base) > 33 and base[32] == "-":
        base = base[33:]
    return base[:-4] if base.endswith(".drv") else base


def _dur(seconds: float) -> str:
    s = int(seconds)
    h, m = s // 3600, (s % 3600) // 60
    if h:
        return f"{h}h{m:02d}m"
    if m:
        return f"{m}m{s % 60:02d}s"
    return f"{s}s"


class BuildProgress:
    """State machine over nix's internal-json log (`@nix {...}` lines) — the same feed nom
    reads. The nix Worker publishes aggregate counters as `result` events: resProgress
    [done, expected, running, failed] on its 'builds' (104) and 'copying paths' (103)
    activities, and the expected download bytes via resSetExpected for file transfers (101).
    Totals GROW while evaluation discovers work, so the bar can honestly step backwards."""

    ACT_FILE_TRANSFER, ACT_COPY_PATHS, ACT_BUILDS, ACT_BUILD = 101, 103, 104, 105
    RES_BUILD_LOG, RES_SET_PHASE, RES_PROGRESS, RES_SET_EXPECTED = 101, 104, 105, 106

    def __init__(self):
        self.kind = {}              # activity id → type (from its start event)
        self.builds = (0, 0, 0, 0)  # done, expected, running, failed
        self.fetches = (0, 0, 0, 0)
        self.dl_expected = 0        # bytes, high-water mark
        self.dl_live = {}           # transfer id → bytes so far
        self.dl_closed = 0          # bytes of finished transfers
        self.building = {}          # build id → [name, t0, phase]
        self.last_log = ""          # most recent build-log line (the "compiling" feel)
        self.errors = []            # error/warning messages, surfaced live and on failure
        self.t0 = time.monotonic()

    def dl_done(self) -> int:
        return self.dl_closed + sum(self.dl_live.values())

    def feed(self, line: str) -> bool:
        """Digest one stdout line; True iff it was internal-json (i.e. not for display)."""
        if not line.startswith("@nix "):
            return False
        try:
            ev = json.loads(line[5:])
        except ValueError:
            return True  # torn line (interleaved writes) — drop it
        act = ev.get("action")
        if act == "start":
            t = ev.get("type", 0)
            self.kind[ev["id"]] = t
            if t == self.ACT_BUILD:
                fields = ev.get("fields") or [""]
                self.building[ev["id"]] = [_pkg_name(str(fields[0])), time.monotonic(), ""]
        elif act == "stop":
            aid = ev.get("id")
            t = self.kind.pop(aid, None)
            self.building.pop(aid, None)
            if t == self.ACT_FILE_TRANSFER:
                self.dl_closed += self.dl_live.pop(aid, 0)
        elif act == "result":
            aid, rtype = ev.get("id"), ev.get("type")
            fields = ev.get("fields") or []
            atype = self.kind.get(aid)
            if rtype == self.RES_PROGRESS:
                if atype == self.ACT_BUILDS and len(fields) >= 4:
                    self.builds = tuple(fields[:4])
                elif atype == self.ACT_COPY_PATHS and len(fields) >= 4:
                    self.fetches = tuple(fields[:4])
                elif atype == self.ACT_FILE_TRANSFER and fields:
                    self.dl_live[aid] = fields[0]
            elif rtype == self.RES_SET_EXPECTED and len(fields) >= 2 and fields[0] == self.ACT_FILE_TRANSFER:
                self.dl_expected = max(self.dl_expected, fields[1])
            elif rtype == self.RES_SET_PHASE and fields and aid in self.building:
                self.building[aid][2] = str(fields[0])
            elif rtype == self.RES_BUILD_LOG and fields:
                self.last_log = _ANSI.sub("", str(fields[0])).strip()[:200]
        elif act == "msg" and ev.get("level", 9) <= 1 and ev.get("msg"):
            if len(self.errors) < 50:
                self.errors.append(_ANSI.sub("", str(ev["msg"])))
        return True


def build_panel(bp: BuildProgress, spin: Spinner, phase: str) -> Panel:
    """The live 'installing update' box: bar + % + package counts, then detail rows."""
    done, total = bp.builds[0] + bp.fetches[0], bp.builds[1] + bp.fetches[1]
    elapsed = _dur(time.monotonic() - bp.t0)
    g = Table.grid(padding=(0, 2))
    g.add_column(width=26)
    g.add_column(overflow="ellipsis", no_wrap=True)
    if total:
        pct = min(100, 100 * done // total)
        g.add_row(ProgressBar(total=total, completed=min(done, total), width=26, complete_style="cyan"),
                  Text(f"{pct:3d}%  ·  {done}/{total} packages  ·  {elapsed}", style="bold"))
    else:
        note = "fetching sources & evaluating…" if bp.dl_done() else "evaluating the new configuration…"
        mib = f"  ·  {bp.dl_done() / 2**20:.0f} MiB" if bp.dl_done() else ""
        g.add_row(spin, Text(f"{note}{mib}  ·  {elapsed}", style="dim"))
    if bp.fetches[1]:
        mib = ""
        if bp.dl_expected:
            mib = f"  ·  {min(bp.dl_done(), bp.dl_expected) / 2**20:.0f}/{bp.dl_expected / 2**20:.0f} MiB"
        g.add_row(Text("⇣ downloads", style="cyan"), Text(f"{bp.fetches[0]}/{bp.fetches[1]}{mib}", style="dim"))
    if bp.builds[1]:
        now = time.monotonic()
        cur = sorted(bp.building.values(), key=lambda b: b[1])[:2]
        names = "  ·  ".join(f"{n} {ph + ' ' if ph else ''}{_dur(now - t)}" for n, t, ph in cur)
        extra = f"  (+{len(bp.building) - 2} more)" if len(bp.building) > 2 else ""
        g.add_row(Text("⚙ builds", style="cyan"),
                  Text(f"{bp.builds[0]}/{bp.builds[1]}" + (f"  ·  {names}{extra}" if names else ""), style="dim"))
    if bp.last_log:
        g.add_row(Text("", style="dim"), Text(bp.last_log, style="dim"))
    if phase:
        g.add_row(Text("→", style="magenta"), Text(phase, style="italic dim"))
    return box(g, "installing update", "cyan")


def apply_update() -> int:
    """Run the privileged apply, rendering its build feed as a live progress panel.

    The wrapper's stdout carries nix internal-json plus plain activation lines; its stderr
    carries the wrapper's own phase logs. The exit code passes through untouched (0 ok ·
    2 reboot-pending · 1 fail). A reader thread + queue decouple parsing from rendering so
    the elapsed timers keep ticking through silent stretches (long link steps, stalled
    downloads). A display failure must never break the pipe (SIGPIPE would abort the
    build), so rendering degrades to a plain drain on any exception."""
    proc = subprocess.Popen(["sudo", "-n", PRIV, "apply"], text=True, errors="replace",
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    state = {"phase": ""}
    lq = queue.Queue(maxsize=10000)  # bounded → pipe-style backpressure if the UI ever lags

    def read_stdout():
        for ln in proc.stdout:
            lq.put(ln)
        lq.put(None)  # EOF sentinel

    def drain_stderr():
        for raw in proc.stderr:
            msg = _ANSI.sub("", raw).strip().removeprefix("[nixsurfer-update] ")
            if msg:
                state["phase"] = msg
                if not console.is_terminal:
                    console.print(Text(f"  {msg}", style="dim"))

    readers = [threading.Thread(target=read_stdout, daemon=True),
               threading.Thread(target=drain_stderr, daemon=True)]
    for th in readers:
        th.start()
    bp = BuildProgress()
    shown = 0

    def pump(out) -> bool:
        """Absorb whatever is queued (waiting ≤0.25s for the first line); True at EOF."""
        nonlocal shown
        eof = False
        for i in range(2000):  # burst cap: floods (kernel logs) parse in bulk, render once
            try:
                ln = lq.get(timeout=0.25) if i == 0 else lq.get_nowait()
            except queue.Empty:
                break
            if ln is None:
                eof = True
                break
            if not bp.feed(ln):
                txt = ln.rstrip()[:200]
                if txt:
                    out(Text(f"  {txt}", style="dim"))
        while shown < len(bp.errors):
            out(Text(bp.errors[shown], style="red"))
            shown += 1
        return eof

    try:
        if console.is_terminal:
            spin = Spinner("dots", style="cyan")
            with Live(build_panel(bp, spin, ""), console=console, refresh_per_second=8, transient=True) as live:
                while not pump(live.console.print):
                    live.update(build_panel(bp, spin, state["phase"]))
        else:
            last = 0.0
            while not pump(console.print):
                now = time.monotonic()
                total = bp.builds[1] + bp.fetches[1]
                if total and now - last > 20:
                    console.print(Text(f"  {bp.builds[0] + bp.fetches[0]}/{total} packages · {_dur(now - bp.t0)}",
                                       style="dim"))
                    last = now
    except Exception as exc:  # display-only guard: the build must outlive UI bugs
        console.print(Text(f"progress display failed ({exc}) — the update itself continues", style="yellow"))
        while True:  # keep the queue draining so the pipe never blocks the build
            try:
                if lq.get(timeout=1) is None:
                    break
            except queue.Empty:
                if proc.poll() is not None:
                    break
    for msg in bp.errors[shown:]:
        console.print(Text(msg, style="red"))
    rc = proc.wait()
    for th in readers:
        th.join(timeout=3)
    if rc not in (0, 2) and state["phase"]:
        console.print(Text(f"  last status: {state['phase']}", style="dim"))
    return rc


def run_apply(yes: bool, build_locally: bool) -> None:
    """Post-consent installation + result handling — shared by the normal flow and by
    --resume-apply relaunches from a bumped engine (ADR-0018)."""
    preflight(yes, build_locally)  # exits unless the install should run now
    console.print("  [dim]sleep stays blocked while the update runs — keep it plugged in, feel free to walk away[/]")
    console.rule("[bold]building & activating[/]")
    rc = apply_update()  # live progress panel fed by the wrapper's internal-json stream
    console.rule()

    if rc == 0:
        console.print(box("[green]✓ done — system updated[/]", "nixsurfer", "green"))
        bye(0)
    if rc == 2:
        console.print(box("[bold]a new kernel was staged[/] — a reboot is needed to load it", "nixsurfer", "cyan"))
        # -y consented to the install, not to a reboot: rebooting ends whoever invoked us (an SSH
        # session, an agent) before they can read how it went, so that step stays a person's.
        if not yes and confirm("  Reboot now?", default=True):
            rrc = priv("reboot", capture=False)[0]
            if rrc == 0:
                # The shutdown ends this process. Until it does, this step has not ended, so the
                # orchestrator starts nothing after it on a machine that is going down.
                console.print(box("rebooting…", "nixsurfer", "cyan"))
                time.sleep(REBOOT_GRACE)
                why = f"the reboot was asked for, and {_dur(REBOOT_GRACE)} later this machine is still up"
            else:
                why = f"the reboot was refused (exit {rrc})"
            console.print(box(f"[yellow]{why}[/] — reboot when you're ready (the new kernel is staged)",
                              "nixsurfer", "yellow"))
            bye(ATTENTION)
        console.print(box("reboot when you're ready (the new kernel is staged)", "nixsurfer", "dim"))
        bye(ATTENTION)
    else:
        console.print(box("[red]✗ update did not complete[/] — the previous generation is still active "
                          "(details above and in the fleet log)", "nixsurfer", "red"))
        bye(1, secs=20)


# ── main ──────────────────────────────────────────────────────────────────────
def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="nixsurfer-update",
                                 description="Check for and install nixsurfer's system update (ADR-0003).")
    ap.add_argument("-y", "--yes", action="store_true",
                    help="consent up front: install an available update without asking, so no terminal "
                         "is needed. Never reboots — a staged kernel is reported and the reboot stays yours. "
                         "Installs a PRE-BUILT update only: if installing would mean building here, it asks "
                         "the estate builder and exits 3.")
    ap.add_argument("--build-locally", action="store_true",
                    help="build on this machine when the update is not pre-built (a kernel takes hours here)")
    ap.add_argument("--resume-apply", action="store_true", help=argparse.SUPPRESS)  # the self-bump relaunch
    args, unknown = ap.parse_known_args(argv)
    # The relaunch argv is a cross-version interface, like the wrapper's exit codes (ADR-0018):
    # an older or newer engine execs this one, so a flag it doesn't know must not kill an install
    # the user already consented to. Typed by a person, an unknown flag is still an error.
    if unknown and not args.resume_apply:
        ap.error(f"unrecognized arguments: {' '.join(unknown)}")
    return args


def main() -> None:
    args = parse_args(sys.argv[1:])
    console.print(box(Text.from_markup("[bold]nixsurfer[/] · system update"), "·", "magenta"))

    if args.resume_apply:
        # We are the freshly staged engine, exec'd mid-run by our predecessor (ADR-0018):
        # network/check/consent already happened — continue straight with the install.
        console.print(box("[bold]update engine refreshed[/] — continuing the installation", "nixsurfer", "cyan"))
        run_apply(args.yes, args.build_locally)
        return

    fl = freshness_line()
    if fl:
        console.print("  " + fl)

    if not wait_online(NET_TIMEOUT):
        bye(UNCHECKED)

    status, short, subject, pending = check()

    if status == "uptodate":
        # "with main" is the whole claim: what main does not have yet is the box below it.
        console.print(box(f"[green]✓ up to date with main[/]   [dim]{short}[/]", "nixsurfer", "green"))
        if pending:
            console.print(pending_box(pending))
        # a notice someone has to act on keeps the window: flagged, and alone it outlasts the 5 s goodbye
        bye(ATTENTION if pending else 0, secs=20 if pending else 5)
    if status == "offline":
        console.print(box("[yellow]offline[/] — can't reach GitHub right now. Skipping; it'll retry next login.",
                          "nixsurfer", "yellow"))
        bye(UNCHECKED)
    if status == "error":
        console.print(box("[red]update check failed[/] — see the messages above; will retry next login",
                          "nixsurfer", "red"))
        bye(1, secs=20)

    # status == "update"
    console.print(box(f"update available   [bold]{short}[/]\n[dim]{subject}[/]", "nixsurfer", "yellow"))
    if pending:
        console.print(pending_box(pending))
    if args.yes:
        console.print("  Install now? [bold cyan]yes[/] [dim](-y)[/]")
    elif not confirm("  Install now?", default=True):
        console.print(box("skipped — it'll be offered again next login", "nixsurfer", "dim"))
        bye(DECLINED)

    engine_bump(args.yes, args.build_locally)  # may exec into a newer engine, which resumes right above (ADR-0018)
    run_apply(args.yes, args.build_locally)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
