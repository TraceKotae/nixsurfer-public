"""nixsurfer-update — login-triggered, consented system update (the user-facing half).

Runs as the user at every Plasma login, and manually from any terminal. It owns the UX:
a boot-settle countdown (kills the startup race), a network gate, the consent prompt,
the post-consent engine self-bump (a changed engine is built first and this process
execs into the new UI with --resume-apply, ADR-0018), and a live build view — a packages
done/total progress bar plus download/compile stats, parsed from the nix internal-json
feed the wrapper streams on stdout. Every PRIVILEGED step — the git pull with the
read-only deploy key, the engine staging/hand-over, the sleep-inhibited build/activate/
rollback, the fleet-logs ledger — runs in the root wrapper `nixsurfer-update-priv`,
invoked passwordlessly via sudo. (ADR-0003/0004/0018.)

`-y` / `--yes` gives the consent on the command line instead of at the prompt, so a run needs
no terminal and no keypress — an SSH session, or an agent reading the output. It grants
nothing new; what it adds to that path is
the self-bump and a readable result. It never reboots: a staged kernel is reported, because a
reboot ends the caller before it can read the outcome. The login terminal never passes it —
consent there is still the prompt (ADR-0003).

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

from rich.console import Console
from rich.panel import Panel
from rich.live import Live
from rich.progress_bar import ProgressBar
from rich.prompt import Confirm
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

PRIV = "/run/current-system/sw/bin/nixsurfer-update-priv"
SETTLE_SECS = 10  # boot-settle countdown (matches nc-repo-sync); visible progress bar
NET_TIMEOUT = 60  # wait this long for real GitHub reachability, then skip gracefully (offline)
STALE_DAYS = 14  # two missed weekly bumps; past this the freshness line stops being dim (ADR-0015 §Revision)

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


def countdown_bar(seconds: int, title: str, label: str, border: str = "cyan", done: str | None = None) -> None:
    """A boxed countdown progress bar — shared by the boot-settle and the goodbye."""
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
    if done:
        console.print(box(Text(done, style="green"), title, "green"))


def bye(code: int = 0, secs: int = 5) -> None:
    """Goodbye countdown, then exit — the fullscreen autostart terminal closes with us."""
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
def settle(seconds: int) -> None:
    """Boxed boot-settle bar — let the session/network finish coming up before we poke them."""
    countdown_bar(seconds, "startup", "letting the system settle", border="cyan", done="✓ settled")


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


def check():
    """Returns ('uptodate'|'update'|'error', short_rev, subject)."""
    spin = Spinner("dots", style="cyan")
    with Live(row_panel(spin, "checking for updates…", "nixsurfer", "cyan"),
              console=console, refresh_per_second=12.5, transient=True):
        rc, out, err = priv("check")  # blocks; Live's refresh thread animates the spinner
    if rc == 0:
        return "uptodate", out.strip().split()[-1] if out.strip() else "", ""
    if rc == 10:
        line = next((ln for ln in out.splitlines() if ln.startswith("UPDATE-AVAILABLE")), "")
        f = line.split("\t")
        return "update", (f[1] if len(f) > 1 else "?"), (f[2] if len(f) > 2 else "")
    # Neither up-to-date nor an update → offline, or a genuine error. Re-test connectivity to tell
    # them apart, so a pulled cable shows a friendly "offline" rather than git's scary
    # "make sure you have the correct access rights and the repository exists".
    if not reachable():
        return "offline", "", ""
    for ln in (err.strip().splitlines()[-3:] if err.strip() else []):
        console.print(f"  [dim]{ln}[/]")
    return "error", "", ""


def _human_size(n: int) -> str:
    """Bytes → MB/GB for the surfaced line (base-2, labelled MB/GB)."""
    mib = n / 2**20
    return f"{mib / 1024:.2f} GB" if mib >= 1024 else f"{mib:.1f} MB"


def reap_trash() -> None:
    """Tidy the Nextcloud desktop-trash — surfaced + best-effort, run every login. The privileged
    `reap` verb purges the .Trash-<uid> dirs the desktop drops on the rclone mounts (which would
    otherwise sync to Nextcloud and eat quota), moving them into Nextcloud's OWN server-side trash
    ('Deleted files', recoverable), and records it in the fleet log. We show what was reclaimed and
    stay silent when there was nothing (or the reaper isn't present). A reap hiccup must never block
    the login, so this is fully guarded + time-boxed."""
    spin = Spinner("dots", style="cyan")
    try:
        with Live(row_panel(spin, "tidying the Nextcloud trash…", "nextcloud", "cyan"),
                  console=console, refresh_per_second=12.5, transient=True):
            p = subprocess.run(["sudo", "-n", PRIV, "reap"], text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        out = p.stdout
    except Exception:
        return
    line = next((ln for ln in out.splitlines() if ln.startswith("REAPED")), "")
    parts = line.split("\t")
    if len(parts) < 3:
        return
    try:
        count, byts = int(parts[1]), int(parts[2])
    except ValueError:
        return
    if count <= 0:
        return
    console.print(box(f"🗑  reclaimed [bold]{_human_size(byts)}[/] · cleared [bold]{count}[/] "
                      f"trashed file(s) from Nextcloud   [dim]recoverable in Deleted files[/]",
                      "nextcloud", "cyan"))


def engine_bump(yes: bool) -> None:
    """Self-update, stage 1 (UI half; ADR-0018). Ask root to `prepare`: when the engine
    files changed in the pulled commit, it builds JUST the engine and stages it; we then
    exec into the staged UI with --resume-apply so THIS run continues under the new code
    (the root half swaps itself at apply step-0). Every failure path falls through to the
    current engine — the full system build renders the real verdict either way. --yes
    rides along, so the relaunched UI never stops at a prompt this run already answered."""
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
        os.execv(exe, [exe, "--resume-apply", *(["--yes"] if yes else [])])
    except OSError as exc:
        console.print(Text(f"  engine relaunch failed ({exc}) — continuing with the current engine", style="dim"))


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


def run_apply(yes: bool) -> None:
    """Post-consent installation + result handling — shared by the normal flow and by
    --resume-apply relaunches from a bumped engine (ADR-0018)."""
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
            priv("reboot", capture=False)
        else:
            console.print(box("reboot when you're ready (the new kernel is staged)", "nixsurfer", "dim"))
            bye(0)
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
                         "is needed. Never reboots — a staged kernel is reported and the reboot stays yours.")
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
        # settle/network/check/consent already happened — continue straight with the install.
        console.print(box("[bold]update engine refreshed[/] — continuing the installation", "nixsurfer", "cyan"))
        run_apply(args.yes)
        return

    fl = freshness_line()
    if fl:
        console.print("  " + fl)

    settle(SETTLE_SECS)
    if not wait_online(NET_TIMEOUT):
        bye(0)

    reap_trash()  # surface + ledger the Nextcloud desktop-trash cleanup (best-effort, every login)

    status, short, subject = check()

    if status == "uptodate":
        console.print(box(f"[green]✓ already up to date[/]   [dim]{short}[/]", "nixsurfer", "green"))
        bye(0)
    if status == "offline":
        console.print(box("[yellow]offline[/] — can't reach GitHub right now. Skipping; it'll retry next login.",
                          "nixsurfer", "yellow"))
        bye(0)
    if status == "error":
        console.print(box("[red]update check failed[/] — see the messages above; will retry next login",
                          "nixsurfer", "red"))
        bye(1, secs=20)

    # status == "update"
    console.print(box(f"update available   [bold]{short}[/]\n[dim]{subject}[/]", "nixsurfer", "yellow"))
    if args.yes:
        console.print("  Install now? [bold cyan]yes[/] [dim](-y)[/]")
    elif not confirm("  Install now?", default=True):
        console.print(box("skipped — it'll be offered again next login", "nixsurfer", "dim"))
        bye(0)

    engine_bump(args.yes)  # may exec into a newer engine, which resumes right above (ADR-0018)
    run_apply(args.yes)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
