"""nc-repo-sync — boot/shutdown git sync for repos living inside the Nextcloud tree.

Live Rich dashboard. Git ops run via subprocess in the foreground (exit codes
preserved); Rich's refresh thread animates the spinners, so the smooth UI is a
zero-cost cosmetic layer over the same logic the bash version had.

`.git` is excluded from Nextcloud sync (a .sync-exclude.lst in the repo tree), so
the git work here is fully decoupled from the Nextcloud client: Nextcloud stays
running throughout (always-on), and the threshold-gated repack is a local HDD
maintenance step that no longer has to pause it.

PATH for git/git-lfs/dbus-send/mountpoint/curl/pkill/setsid/notify-send is
injected by the nix wrapper (wrapProgram). `nextcloud` resolves from the session
PATH: the system's desktop client, which nixsurfer-unlock starts. The power off is no
longer done here — poweroff-orchestrator owns it (ADR 0003); --mode shutdown just
syncs and reports ok/fail via its exit code.

Repos are one-way mirrors of origin by default. The exceptions — trees that are
WRITTEN through Nextcloud — opt out with a committed `.nc-repo-sync` marker at
their root saying `two-way` (see MARKER below). The marker is committed on
purpose: it survives a wipe-and-reclone and is the same on every machine that
clones the repo, so the sync policy is a property of the repo rather than of
this script.

A two-way repo is an Obsidian vault, and a vault session (obsidian-vault, ADR 0010)
runs this scoped: --repo syncs only the named repos and gates only their hosts,
--yes commits and reconciles without the y/N, --message names those commits, and
--vaults prints the vaults for obsidian-vault to list, and --discard puts a vault
back to its last commit when a session ends with n. A two-way commit never takes
in a .obsidian folder other than the vault's own: Obsidian writes one into any
folder it is asked to open, so a stray is left out of git and notified (VAULT_DIR).

Two machines commit the vaults, NixMain and nixsurfer, and Nextcloud brings each
one's files to the other before git brings its commits. So a two-way run first
takes in what origin already has (absorb_origin): a file that already holds
origin's version, or one origin had on the way to it, is not a change of this
machine's, and only what is left is committed. A history that diverged anyway is
merged; only a conflict git cannot resolve goes to a branch for a hand. The
Nextcloud client's own files never reach git (CLIENT_FILES), and a folder
Nextcloud brought without its .git gets one from the origin its marker names
(--attach).

A COPY OF THIS FILE runs on NixMain: github.com/TraceKotae/TracesZaneyOS,
modules/home/nc-repo-sync.py. Both machines commit to the same vault repos under these
rules, so a fix made here may be needed there too, and a fix made there may be
needed here: change both, never one. The copies differ only in the machine block
below and in the comments that name each machine's own tools; compare them first:
  diff <zaneyos clone>/modules/home/nc-repo-sync.py <this clone>/modules/nc-repo-sync.py
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time
import tty
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.progress_bar import ProgressBar
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

# ── this machine ── the NixMain copy differs from this file here (see the top) ──
# The tree the Nextcloud desktop client keeps (one connection, the account's root to ~/NCRepoSync), on the root disk
# (/home, always mounted). Both handed over by modules/obsidian-vault.nix, which spells them once.
REPOS_DIR = Path(os.environ["NC_REPO_SYNC_TREE"])
MOUNT = os.environ["NC_REPO_SYNC_MOUNT"]
# ── end of this machine ──
LOG_DIR = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state"))) / "nc-repo-sync"
LOG_FILE = LOG_DIR / "sync.log"
LOOSE_THRESHOLD = 2000
PUSH_TIMEOUT = 300
FETCH_TIMEOUT = 120
NC = "com.nextcloudgmbh.Nextcloud"
# Bucket dir → nerd-font glyph. Iteration order is both gate order and display
# order. A bucket is only a filing drawer: the remote always comes from the
# repo's own origin, so a misfiled repo still syncs to the right place — the
# icon is the only thing that lies. Swap glyphs to taste.
BUCKETS = {
    "github": "",  # nf-fa-github
    "gitlab": "",  # nf-dev-gitlab
    "forge": "",   # nf-fa-server — the estate's self-hosted GitLab
}

# Per-repo sync mode. The first non-blank, non-comment line of a COMMITTED marker
# file at the repo root names the mode:
#
#   mirror   one-way. The checkout is a read-only reflection of origin: fetch,
#            hard-reset onto the remote's default branch, drop untracked cruft.
#            Never commits, never pushes, never prompts. For trees nothing local
#            writes to — the discard IS the contract, not a failure.
#   two-way  the historical reconcile: commit local changes, merge origin, push.
#            For trees WRITTEN through Nextcloud (the Obsidian vaults take edits
#            from mobile), where the checkout is a working copy and discarding
#            local state would lose real work.
#
# NO MARKER AT ALL means `mirror`: that is what nearly every repo wants, so the
# file marks the exception rather than the rule and the common case stays empty.
#
# But a marker that EXISTS and cannot be understood means `two-way`, NOT the
# default. Writing the file is itself a signal that this repo is special, and the
# only reason to write one is to ask for two-way — so an ambiguous declaration is
# never resolved in the direction that discards work. Absence is a statement;
# a garbled presence is a question, and questions get the safe answer.
#
# A later line `origin <url>` names the repo's origin. .git never syncs, so a machine
# that receives the tree through Nextcloud has the files without the repo: --attach
# gives such a folder its .git from that origin and leaves the files as they are
# (nixsurfer, or this machine after a reinstall).
MARKER = ".nc-repo-sync"
MODES = ("mirror", "two-way")
DEFAULT_MODE = "mirror"       # no marker file at all
MARKER_FALLBACK = "two-way"   # marker present but empty/garbled/unreadable
ORIGIN_KEY = "origin"         # the marker line that names the origin, for --attach
COMMIT_MESSAGE = "sync: local changes"  # a two-way commit's message, before its timestamp
ZERO = "0" * 40               # `git diff --raw`'s blob for a side the path is missing from
ATTACH_IDLE_WAIT = 300        # seconds --attach waits for the client to finish bringing folders

# The Nextcloud client's own files at the root of each folder it syncs: its journal and
# its log (measured on NixMain: .sync_<id>.db with -wal and -shm, .nextcloudsync.log; the
# older names too). Both machines sync the account's root, so today they sit above every
# repo; a sync folder set up for one repo would put them in it. They never reach git:
# fit_for_nextcloud lists them in the repo's info/exclude, which status, add, stash and
# clean all honour, before any git step on it.
#
# Nextcloud carries no permissions either: a file it brings has lost its execute bit, and a
# commit of that would take the loss to every machine, then flap with the next checkout. So
# fit_for_nextcloud also sets core.fileMode false — git stops reading the bit from the files
# (Daniel, 2026-10-29: "needed on nixmain and nixsurfer both"). An executable a vault really
# needs is marked in the index (`git update-index --chmod=+x`).
CLIENT_FILES = ("/.sync_*.db*", "/._sync_*.db*", "/.nextcloudsync.log*", "/.owncloudsync.log*")
CLIENT_FILES_NOTE = "# the Nextcloud client's own files (nc-repo-sync, CLIENT_FILES)"

# Every two-way repo is an Obsidian vault (obsidian-vault, ADR 0010). The vault is the
# repo's vault/ folder — the campaign repos keep their notes there, beside the publish
# stub and the pipeline queues — or the repo itself when it has none (obsidian-private).
# Its settings live in <vault>/.obsidian. Any other .obsidian folder is a stray, written
# when a folder that is not the vault was opened as one: a two-way commit leaves it out
# and says so. Deleting a stray is its cure, so a deletion is committed like any other.
VAULT_DIR = "vault"
OBSIDIAN = ".obsidian"

console = Console()
_lock_fh = None


# ── primitives ───────────────────────────────────────────────────────────────
def logline(msg: str) -> None:
    with LOG_FILE.open("a") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")


def run(*cmd: str, timeout=None, log=True) -> int:
    """Run cmd, append combined output to the log, return exit code."""
    try:
        p = subprocess.run(cmd, timeout=timeout, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except subprocess.TimeoutExpired:
        logline(f"TIMEOUT ({timeout}s): {' '.join(cmd)}")
        return 124
    except FileNotFoundError:
        logline(f"NOT FOUND: {cmd[0]}")
        return 127
    if log and p.stdout:
        logline(p.stdout.rstrip())
    return p.returncode


def out(*cmd: str, timeout=None, stdin_text: str | None = None) -> tuple[int, str]:
    """Run cmd (stdin_text on its stdin, if given), return (exit code, stdout)."""
    try:
        p = subprocess.run(cmd, timeout=timeout, text=True, input=stdin_text,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return p.returncode, p.stdout
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return 1, ""


def notify(title: str, body: str) -> None:
    subprocess.run(["notify-send", "--app-name=NC-Repo-Sync", "--urgency=critical",
                    "--icon=dialog-warning", title, body],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def hold_console(msg: str = "") -> None:
    if msg:
        console.print(f"\n  {msg}")
    if console.is_terminal:
        try:
            console.input("  [dim]Press Enter to close…[/]")
        except EOFError:
            pass


def abort(msg: str) -> None:
    logline(f"ABORT: {msg}")
    notify("NC-Repo-Sync: aborted", msg)
    hold_console(f"[red]{msg}[/]")
    sys.exit(1)


def retry(fn, attempts: int, delay: int) -> int:
    d = delay
    for a in range(1, attempts + 1):
        if fn() == 0:
            return 0
        if a < attempts:
            time.sleep(d)
            d *= 2
    return 1


# ── Nextcloud (freedesktop CloudProviders over dbus-send) ─────────────────────
def _dbus(path: str, *args: str) -> str:
    rc, o = out("dbus-send", "--session", f"--dest={NC}", "--type=method_call",
                "--print-reply", path, *args)
    return o if rc == 0 else ""


def nc_folders() -> list[str]:
    o = _dbus("/com/nextcloudgmbh/Nextcloud",
              "org.freedesktop.DBus.ObjectManager.GetManagedObjects")
    return re.findall(r'object path "/com/nextcloudgmbh/Nextcloud/Folder/(\d+)"', o)


def nc_status() -> str:
    """'idle' (all folders Status==1) | 'busy' | 'down' (client not up)."""
    folders = nc_folders()
    if not folders:
        return "down"
    for idx in folders:
        o = _dbus(f"/com/nextcloudgmbh/Nextcloud/Folder/{idx}",
                  "org.freedesktop.DBus.Properties.Get",
                  "string:org.freedesktop.CloudProviders.Account", "string:Status")
        m = re.search(r"int32 (\d+)", o)
        if not m or m.group(1) != "1":
            return "busy"
    return "idle"


def nc_detail() -> str:
    folders = nc_folders()
    if not folders:
        return ""
    o = _dbus(f"/com/nextcloudgmbh/Nextcloud/Folder/{folders[0]}",
              "org.freedesktop.DBus.Properties.Get",
              "string:org.freedesktop.CloudProviders.Account", "string:StatusDetails")
    m = re.search(r'variant\s+string "([^"]*)"', o)
    return m.group(1) if m else ""


def nc_running() -> bool:
    return run("pgrep", "-f", "nextcloud --background", log=False) == 0


def start_nextcloud() -> int:
    logline("Starting Nextcloud (ioniced wrapper)…")
    subprocess.Popen(["setsid", "nextcloud", "--background"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


# ── misc gates ───────────────────────────────────────────────────────────────
def reachable(host: str) -> bool:
    return run("curl", "-sS", "-o", "/dev/null", "--max-time", "8", f"https://{host}", log=False) == 0


def remote_host(url: str) -> str:
    for p in ("ssh://", "https://", "http://", "git://"):
        if url.startswith(p):
            url = url[len(p):]
    return url.split("@")[-1].split("/")[0].split(":")[0]


def acquire_lock() -> None:
    global _lock_fh
    _lock_fh = (LOG_DIR / "lock").open("w")
    try:
        fcntl.flock(_lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        console.print("  [yellow]Another nc-repo-sync is running — waiting…[/]")
        fcntl.flock(_lock_fh, fcntl.LOCK_EX)


def confirm_countdown(message: str, seconds: int = 20) -> bool:
    """Single-keypress y/N with a visible countdown; registers immediately (no
    Enter) and defaults to N after `seconds`."""
    if not sys.stdin.isatty():
        return False
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    ans = False
    try:
        with Live(console=console, refresh_per_second=12.5, transient=True) as live:
            end = time.monotonic() + seconds
            while True:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    break
                bar = ProgressBar(total=seconds, completed=seconds - remaining,
                                  width=16, complete_style="yellow")
                row = Table.grid(padding=(0, 2))
                row.add_column()
                row.add_column()
                row.add_column()
                row.add_column()
                row.add_row(Text(f"  {message}", style="bold"),
                            Text("[y/N]", style="bold yellow"), bar,
                            Text(f"{int(remaining) + 1}s", style="dim"))
                live.update(row)
                r, _, _ = select.select([sys.stdin], [], [], min(0.15, remaining))
                if r:
                    ch = os.read(fd, 1).decode(errors="ignore").lower()
                    if ch == "y":
                        ans = True
                        break
                    if ch in ("n", "\r", "\n", "\x1b"):
                        ans = False
                        break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    return ans


def _box(text: str, title: str, border: str) -> Panel:
    return Panel(text if isinstance(text, Text) else Text.from_markup(text),
                 title=f"[bold]{title}[/]", title_align="left", border_style=border, padding=(0, 1))


_GATE_GLYPH = {"ok": ("✓", "green"), "fail": ("✗", "red")}


def _border(states) -> str:
    """cyan while any task is pending/running, red if any failed, else green."""
    if not states or any(s in ("pending", "work") for s in states):
        return "cyan"
    return "red" if any(s == "fail" for s in states) else "green"


def step_panel(rows, spin: Spinner, title: str, final: bool = False) -> Panel:
    """Bordered panel of [name, detail, state] rows. Border is cyan while live;
    pass final=True for the persisted render to go green (all ok) / red (any fail)."""
    t = Table.grid(padding=(0, 2))
    t.add_column(width=1)
    t.add_column()
    t.add_column()
    for name, detail, state in rows:
        g = spin if state in ("work", "pending") else Text(*_GATE_GLYPH[state])
        t.add_row(g, Text(name), Text(detail, style="dim"))
    border = _border([r[2] for r in rows]) if final else "cyan"
    return Panel(t, title=f"[bold]{title}[/]", title_align="left", border_style=border, padding=(0, 1))


def run_gate(rows, i: int, live: Live, spin: Spinner, detail: str, check,
             timeout: int, interval: int, detail_fn=None) -> bool:
    """Poll check() until True or timeout, ticking the pre-populated row
    (with retry/elapsed info) inside the gates panel."""
    rows[i][1] = "checking…"
    rows[i][2] = "work"
    live.update(step_panel(rows, spin, "gates"))
    start = time.monotonic()
    end = start + timeout
    attempt = 0
    ok = False
    while time.monotonic() < end:
        attempt += 1
        if check():
            ok = True
            break
        elapsed = int(time.monotonic() - start)
        extra = f"{detail_fn()} · " if detail_fn else ""
        rows[i][1] = f"{extra}waiting {elapsed}s/{timeout}s · try {attempt}, next +{interval}s"
        live.update(step_panel(rows, spin, "gates"))
        time.sleep(interval)
    rows[i][1] = detail if ok else f"timed out · {attempt} tries over {timeout}s"
    rows[i][2] = "ok" if ok else "fail"
    live.update(step_panel(rows, spin, "gates"))
    return ok


def maint_step(rows, live: Live, spin: Spinner, title: str, name: str, action) -> int:
    """Run action() while ticking its row inside the maintenance panel."""
    rows.append([name, "working…", "work"])
    i = len(rows) - 1
    live.update(step_panel(rows, spin, title))
    rc = action()
    rc = rc if isinstance(rc, int) else 0
    rows[i][1] = "done" if rc == 0 else "failed"
    rows[i][2] = "ok" if rc == 0 else "fail"
    live.update(step_panel(rows, spin, title))
    return rc


def wait_nc_idle(timeout: int, poll: int, title: str = "nextcloud",
                 grace: int = 0, stable: int = 1) -> bool:
    """Wait until Nextcloud reports idle. The client takes a few seconds to
    notice files we just wrote (inotify + its own batching), during which it
    still reports a stale 'idle' — so after a sync that changed the tree, pass
    `grace` (seconds before the first check) and `stable` (consecutive idle
    polls required) to keep just-merged files from slipping past the gate."""
    spin = Spinner("dots", style="cyan")
    rows = [["nextcloud", "checking…", "work"]]
    state = "down"
    streak = 0
    deadline = time.monotonic() + timeout
    with Live(step_panel(rows, spin, title), console=console, refresh_per_second=12.5, transient=True) as live:
        for s in range(grace, 0, -1):
            rows[0][1] = f"letting Nextcloud notice changes · {s}s"
            live.update(step_panel(rows, spin, title))
            time.sleep(1)
        while time.monotonic() < deadline:
            state = nc_status()
            if state == "idle":
                streak += 1
                if streak >= stable:
                    break
                rows[0][1] = f"idle · confirming {streak}/{stable}"
            else:
                streak = 0
                rows[0][1] = "starting up" if state == "down" else (nc_detail() or "syncing")
            live.update(step_panel(rows, spin, title))
            time.sleep(poll)
    ok = state == "idle" and streak >= stable
    rows[0] = (["nextcloud", "idle", "ok"] if ok
               else ["nextcloud", f"not idle after {timeout}s", "fail"])
    console.print(step_panel(rows, spin, title, final=True))
    return ok


# ── repos ────────────────────────────────────────────────────────────────────
@dataclass
class Repo:
    path: Path
    name: str
    host: str
    mode: str = DEFAULT_MODE
    state: str = "pending"
    detail: str = "queued"
    loose: int = 0


def read_mode(repo_dir: Path) -> str:
    """Mode from the repo's committed marker. No marker → DEFAULT_MODE (mirror);
    a marker that exists but says nothing usable → MARKER_FALLBACK (two-way).
    See the MARKER block for why those two differ."""
    try:
        text = (repo_dir / MARKER).read_text(encoding="utf-8")
    except FileNotFoundError:
        return DEFAULT_MODE
    except OSError as e:
        logline(f"{repo_dir.name}: {MARKER} unreadable ({e}) — using {MARKER_FALLBACK}")
        return MARKER_FALLBACK
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip().lower()
        if not line:
            continue
        if line in MODES:
            return line
        logline(f"{repo_dir.name}: unknown mode {line!r} in {MARKER} — using {MARKER_FALLBACK}")
        return MARKER_FALLBACK
    logline(f"{repo_dir.name}: {MARKER} declares no mode — using {MARKER_FALLBACK}")
    return MARKER_FALLBACK


def read_origin(repo_dir: Path) -> str | None:
    """The origin a repo's marker names on its `origin <url>` line (ORIGIN_KEY), or None."""
    try:
        text = (repo_dir / MARKER).read_text(encoding="utf-8")
    except OSError:
        return None
    for raw in text.splitlines():
        words = raw.split("#", 1)[0].split()
        if len(words) == 2 and words[0].lower() == ORIGIN_KEY:
            return words[1]
    return None


def discover() -> list[Repo]:
    repos: list[Repo] = []
    for host in BUCKETS:
        d = REPOS_DIR / host
        if not d.is_dir():
            continue
        for sub in sorted(d.iterdir()):
            # a hidden folder is never a repo: --attach builds a .git in one beside the folder
            if not sub.name.startswith(".") and (sub / ".git").is_dir():
                repos.append(Repo(path=sub, name=sub.name, host=host, mode=read_mode(sub)))
    return repos


def select_repos(repos: list[Repo], wanted: list[str]) -> list[Repo]:
    """The repos --repo names: a folder name, or bucket/name where two buckets share
    one. A name that matches no repo, or more than one, is refused, never skipped."""
    chosen: list[Repo] = []
    for w in wanted:
        hits = [r for r in repos if w in (r.name, f"{r.host}/{r.name}")]
        if len(hits) == 1:
            if hits[0] not in chosen:
                chosen.append(hits[0])
            continue
        if not hits and not os.path.ismount(MOUNT):
            abort(f"--repo {w}: {MOUNT} is not mounted")
        abort(f"--repo {w}: " + (f"no such repo under {REPOS_DIR}" if not hits else
                                 "ambiguous — " + ", ".join(f"{r.host}/{r.name}" for r in hits)))
    return chosen


def vault_root(repo_dir: Path) -> Path:
    """The folder Obsidian opens for a two-way repo: its vault/, else the repo itself."""
    d = repo_dir / VAULT_DIR
    return d if d.is_dir() else repo_dir


def print_vaults() -> None:
    """obsidian-vault's list: every two-way repo and the folder Obsidian opens in it, as
    JSON. The tree is on a mount, so an absent mount fails — it is never an empty list."""
    if not os.path.ismount(MOUNT):
        print(f"nc-repo-sync: {MOUNT} is not mounted", file=sys.stderr)
        sys.exit(1)
    print(json.dumps([{"name": r.name, "bucket": r.host, "repo": str(r.path),
                       "root": str(vault_root(r.path))}
                      for r in discover() if r.mode == "two-way"], indent=1))
    sys.exit(0)


def fit_for_nextcloud(path: Path) -> bool:
    """Make a repo whose tree Nextcloud carries fit for it (CLIENT_FILES): the client's own
    files out of git — whatever pattern the repo's info/exclude lacks — and the execute bit
    not read from the files (core.fileMode false). Machine-local, like .git itself, and run
    before every git step on a repo, so a fresh clone or attach is covered from its first
    run. False if either could not be written."""
    if out("git", "-C", str(path), "config", "--get", "core.fileMode")[1].strip() != "false" \
            and run("git", "-C", str(path), "config", "core.fileMode", "false", log=False) != 0:
        logline(f"{path.name}: could not set core.fileMode false")
        return False
    rc, p = out("git", "-C", str(path), "rev-parse", "--git-path", "info/exclude")
    if rc != 0 or not p.strip():
        return False
    f = Path(p.strip())
    f = f if f.is_absolute() else path / f
    try:
        have = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
        missing = [x for x in CLIENT_FILES if x not in have]
        if missing:
            f.parent.mkdir(parents=True, exist_ok=True)
            with f.open("a", encoding="utf-8") as fh:
                fh.write(("\n" if have and have[-1].strip() else "") + "\n".join([CLIENT_FILES_NOTE, *missing]) + "\n")
    except OSError as e:
        logline(f"{path.name}: could not write {f} ({e})")
        return False
    return True


def status_entries(path: Path) -> list[tuple[str, str]] | None:
    """`git status` as (XY, path) pairs, every untracked file on its own; None when git could
    not be read. --no-renames: a move is its deletion and its addition, each judged alone."""
    rc, o = out("git", "-C", str(path), "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames")
    if rc != 0:
        return None
    fields = o.split("\0")
    entries: list[tuple[str, str]] = []
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        if "R" in entry[:2] or "C" in entry[:2]:
            i += 1  # -z gives a rename's original path a field of its own
        entries.append((entry[:2], entry[3:]))
    return entries


def absorb_origin(repo: Repo, branch: str) -> tuple[bool, int]:
    """Take in what origin already has before anything here counts as a change of this
    machine's. Returns (ok, paths taken in); not ok means the tree is not as git now thinks,
    and nothing may be committed or discarded on it this run.

    Nextcloud brings another machine's edits into this tree before git brings its commits, so
    with HEAD behind origin they look like changes made here — and a note created there is an
    untracked file in the way of the merge (fired 2026-10-29: the reconcile's stash pop then
    failed, "already exists, no checkout"). For each path origin changed since HEAD, the file
    here holds origin's version (delivered), still holds HEAD's (not delivered yet: written
    from origin now), holds one origin had on the way (delivered by a machine that was behind
    itself: written from origin too), or one origin never had (changed on both sides). Only
    when HEAD is an ancestor of origin and no path changed on both sides; then HEAD moves to
    origin and the delivered files stay as they are. Otherwise nothing is touched, and the
    commit and merge decide.

    A version origin had on the way can also sit in a path origin ended as HEAD has it: a job
    it queued and then moved on, a note it wrote and deleted again. That file is put back to
    origin's version as well; any other change in such a path is this machine's, and stays."""
    cd, target = str(repo.path), f"origin/{branch}"
    if run("git", "-C", cd, "rev-parse", "-q", "--verify", target, log=False) != 0:
        return True, 0
    head = out("git", "-C", cd, "rev-parse", "-q", "--verify", "HEAD")[1].strip()
    if not head or head == out("git", "-C", cd, "rev-parse", target)[1].strip():
        return True, 0
    if run("git", "-C", cd, "merge-base", "--is-ancestor", "HEAD", target, log=False) != 0:
        return True, 0  # commits here origin lacks: the merge takes it from there
    rc, raw = out("git", "-C", cd, "diff", "--raw", "-z", "--no-renames", "--no-abbrev", "HEAD", target)
    if rc != 0:
        return False, 0
    fields = raw.split("\0")
    changed = []  # (path, HEAD's blob, origin's blob)
    for meta, p in zip(fields[0::2], fields[1::2]):
        m = meta.split()
        if len(m) < 5 or "\n" in p:
            return True, 0
        changed.append((p, None if m[2] == ZERO else m[2], None if m[3] == ZERO else m[3]))
    # the paths changed here that origin ended as HEAD has them, each with that one blob (None:
    # neither has it) — those that hold a file here or nothing, as git would keep them
    entries = status_entries(repo.path)
    if entries is None:
        return False, 0
    known = {p for p, _, _ in changed}
    rest = [p for _, p in entries if p not in known and "\n" not in p]
    rest = sorted({p for p in rest if (repo.path / p).is_file() or not (repo.path / p).exists()})
    kept = blobs_at(repo, "HEAD", rest)
    if kept is None:
        return False, 0
    files = [p for p in [*known, *kept] if (repo.path / p).is_file()]
    # the blob each file would be, filters applied (LFS gives its pointer, measured)
    rc, hashed = out("git", "-C", cd, "hash-object", "--stdin-paths", stdin_text="".join(f"{p}\n" for p in files))
    hashes = hashed.split()
    if rc != 0 or len(hashes) != len(files):
        return False, 0
    here = dict(zip(files, hashes))
    # a file origin stopped tracking and now ignores is untracked there, not deleted: it stays
    # here as it is, whatever this machine did to it (Obsidian's workspace.json, 2026-10-29) —
    # and one that neither has and origin ignores was never one of its versions to go back to
    untracked = origin_ignores(repo, target, [p for p, _, o in changed if o is None and p in here])
    ignored = origin_ignores(repo, target, [p for p, b in kept.items() if b is None and p in here])
    writes, removes, delivered, unsure = [], [], 0, []
    for p, h, o in changed:
        t = here.get(p)
        if p in untracked:
            continue
        if t is None and (repo.path / p).exists():
            return True, 0  # a folder, or something else where git keeps a file
        if t == o:
            delivered += 1
        elif t == h:
            (writes if o else removes).append(p)
        else:
            unsure.append((p, h, o, t))
    unsure += [(p, b, b, here.get(p)) for p, b in kept.items() if p not in ignored and here.get(p) != b]
    # neither HEAD's version nor origin's, but one origin had on the way: it came through
    # Nextcloud from a machine whose tree was at that commit, and is written from origin like a
    # file not yet delivered (fired 2026-11-20: ObsidianAI wrote a note in the Daily vault twice
    # more after the version Nextcloud had brought; that one note kept the whole tree out, and
    # the 132 files Nextcloud had delivered were committed as this machine's and went to a
    # conflict branch). Only a version origin never had changed on both sides.
    older = []
    if unsure:
        had = versions_between(repo, target, [p for p, _, _, _ in unsure])
        if had is None:
            return False, 0
        both = [p for p, h, o, t in unsure if h != o and t not in had[p]]
        for p in both:
            logline(f"{repo.name}: {p} changed here and in origin — not taken in, the merge decides")
        if both:
            return True, 0
        older = [(p, o) for p, _, o, t in unsure if t in had[p]]
        for p, o in older:
            (writes if o else removes).append(p)
    # origin's version written first and HEAD moved last: a run cut off in between leaves files
    # that hold origin's version, which the next run counts as delivered
    for i in range(0, len(writes), 100):
        if run("git", "-C", cd, "checkout", "-q", target, "--", *(f":(literal){p}" for p in writes[i:i + 100])) != 0:
            return False, 0
    for p in removes:
        (repo.path / p).unlink(missing_ok=True)
        d = (repo.path / p).parent
        while d != repo.path and d.is_dir() and not any(d.iterdir()):
            d.rmdir()
            d = d.parent
    if run("git", "-C", cd, "reset", "-q", target) != 0:
        return False, 0
    for p, _ in older:
        logline(f"{repo.name}: {p} held an older version of origin's — put back to origin's")
    logline(f"{repo.name}: took in origin's {len(changed)} change(s) — {delivered} already here "
            f"(Nextcloud), {len(writes)} written, {len(removes)} removed, {len(untracked)} no longer tracked")
    return True, len(changed) + sum(p in kept for p, _ in older)


def blobs_at(repo: Repo, rev: str, paths: list[str]) -> dict[str, str | None] | None:
    """The blob each of `paths` is at `rev`, None where `rev` lacks it; a path that is something
    else there (a folder, a submodule) is left out. None when git could not be read."""
    if not paths:
        return {}
    rc, o = out("git", "-C", str(repo.path), "cat-file", "--batch-check",
                stdin_text="".join(f"{rev}:{p}\n" for p in paths))
    lines = o.rstrip("\n").split("\n")
    if rc != 0 or len(lines) != len(paths):
        return None
    found: dict[str, str | None] = {}
    for p, line in zip(paths, lines):
        if line.endswith(" missing"):
            found[p] = None
        elif line.split()[1:2] == ["blob"]:
            found[p] = line.split()[0]
    return found


def versions_between(repo: Repo, target: str, paths: list[str]) -> dict[str, set[str | None]] | None:
    """Every version that a commit origin has and HEAD lacks gave each of `paths`: its blob, or
    None where the commit deleted it. A merge is read against each of its parents, so what a
    side branch wrote is among them. The whole range is read and the paths picked from it, so
    no number of paths can outgrow a command line. None when git could not be read."""
    rc, raw = out("git", "-C", str(repo.path), "log", "--format=", "--raw", "-z", "--no-renames",
                  "--no-abbrev", "--diff-merges=separate", f"HEAD..{target}")
    if rc != 0:
        return None
    had: dict[str, set[str | None]] = {p: set() for p in paths}
    fields = raw.split("\0")
    i = 0
    while i + 1 < len(fields):
        m = fields[i].lstrip("\n").split()
        if len(m) == 5 and m[0].startswith(":"):  # `:<mode> <mode> <blob> <blob> <status>`, its path next
            if fields[i + 1] in had:
                had[fields[i + 1]].add(None if m[3] == ZERO else m[3])
            i += 2
        else:
            i += 1
    return had


def origin_ignores(repo: Repo, target: str, paths: list[str]) -> set[str]:
    """Which of `paths` the .gitignore files in `target`'s tree ignore. git reads ignore rules
    only from a working tree, so origin's are laid out in a scratch one and asked there."""
    if not paths:
        return set()
    with tempfile.TemporaryDirectory(prefix="nc-repo-sync-") as td:
        if run("git", "init", "-q", td, log=False) != 0:
            return set()
        dirs = {PurePosixPath(p).parent for p in paths}
        for d in {a for d in dirs for a in (d, *d.parents)}:
            rel = ".gitignore" if str(d) == "." else f"{d}/.gitignore"
            rc, text = out("git", "-C", str(repo.path), "show", f"{target}:{rel}")
            if rc == 0:
                (Path(td) / rel).parent.mkdir(parents=True, exist_ok=True)
                (Path(td) / rel).write_text(text, encoding="utf-8")
        _, o = out("git", "-C", td, "check-ignore", "--no-index", "--stdin",
                   stdin_text="".join(f"{p}\n" for p in paths))
    return {line for line in o.splitlines() if line}


def discard_repos(repos: list[Repo]) -> int:
    """--discard: put a two-way repo back to origin's last commit — a vault session's `n` at
    close (ADR 0010). It fetches first and takes in what origin already has (absorb_origin):
    another machine's commit that Nextcloud brought here belongs to origin, not to this
    session, and setting it aside would revert it on every machine. So without origin it
    refuses: it cannot tell the two apart. The changes are set aside in the repo's git stash,
    never pushed and never popped by the sync, so a mistaken n can be taken back (`git stash
    list`). Every path set aside is logged. Exit 1 if a repo did not come back clean."""
    failed = False

    def fail(r: Repo, why: str) -> None:
        nonlocal failed
        failed = True
        console.print(_box(Text(f"✗ {r.name}: {why}", style="red"), "discard", "red"))

    for r in repos:
        if r.mode != "two-way":
            abort(f"--discard {r.name}: a {r.mode} — only a two-way repo holds changes of its own")
        cd = str(r.path)
        if not fit_for_nextcloud(r.path):
            fail(r, "could not keep Nextcloud's own files out of git — nothing discarded")
            continue
        if run("git", "-C", cd, "fetch", "origin", timeout=FETCH_TIMEOUT) != 0:
            fail(r, "could not fetch origin, so another machine's changes cannot be told apart — nothing discarded")
            continue
        branch = out("git", "-C", cd, "symbolic-ref", "--short", "HEAD")[1].strip()
        if branch and not absorb_origin(r, branch)[0]:
            fail(r, f"could not take in what origin has — nothing discarded, see {LOG_FILE}")
            continue
        rc, changed = out("git", "-C", cd, "status", "--porcelain", "--untracked-files=all")
        changed = changed.rstrip()
        if rc != 0:
            fail(r, "git status failed — nothing discarded")
            continue
        n = len(changed.splitlines()) if changed else 0
        if n:
            logline(f"{r.name}: DISCARD — {n} change(s) set aside in git stash:")
            logline(changed)
            run("git", "-C", cd, "stash", "push", "--include-untracked",
                "-m", f"discarded at close {datetime.now():%Y-%m-%d %H:%M:%S}")
        # still behind origin (a note changed on both sides kept the absorb out): the tree is
        # clean now, so origin's commit is a fast-forward
        if branch and run("git", "-C", cd, "merge-base", "--is-ancestor", "HEAD", f"origin/{branch}", log=False) == 0:
            run("git", "-C", cd, "merge", "--ff-only", f"origin/{branch}")
        if out("git", "-C", cd, "status", "--porcelain", "--untracked-files=all")[1].strip():
            fail(r, f"still changed after the stash — see {LOG_FILE}")
            continue
        if not n:
            console.print(_box(Text(f"{r.name}: no changes — nothing to discard", style="dim"), "discard", "dim"))
            continue
        console.print(_box(Text(f"✓ {r.name}: {n} change(s) discarded — set aside in git stash", style="green"),
                           "discard", "green"))
    return 1 if failed else 0


def print_changes(repos: list[Repo]) -> None:
    """--changes: what a vault session's close lists for each repo — fetched, what origin
    already has taken in (absorb_origin), then its own changes as `git status` shows them —
    as JSON on the last line. `fetched` false: origin was out of reach or could not be taken
    in, so changes another machine already committed may be among them, and nothing may be
    discarded on that list. `changes` null: git could not be read."""
    res = []
    for r in repos:
        if r.mode != "two-way":
            abort(f"--changes {r.name}: a {r.mode} — only a two-way repo holds changes of its own")
        item: dict = {"name": r.name, "fetched": False, "changes": None}
        cd = str(r.path)
        if fit_for_nextcloud(r.path):
            branch = out("git", "-C", cd, "symbolic-ref", "--short", "HEAD")[1].strip()
            item["fetched"] = (run("git", "-C", cd, "fetch", "origin", timeout=FETCH_TIMEOUT) == 0
                               and bool(branch) and absorb_origin(r, branch)[0])
            entries = status_entries(r.path)
            if entries is not None:
                item["changes"] = [f"{xy} {p}" for xy, p in entries]
        res.append(item)
    print(json.dumps(res))
    sys.exit(0 if all(i["changes"] is not None for i in res) else 1)


def attach_one(folder: Path, url: str) -> bool:
    """Give `folder` a .git from `url`, the files left as Nextcloud brought them: HEAD and the
    index at origin's default branch, so what is here and not in origin shows as changes.
    Built beside the folder (a hidden one, which discover skips) and moved in only when
    complete, so a cut-off attach never leaves a half repo for the sync to commit into."""
    tmp = folder.parent / f".attach-{folder.name}"
    shutil.rmtree(tmp, ignore_errors=True)  # what an attach that was cut off left
    gd = tmp / ".git"
    g = ("git", f"--git-dir={gd}", f"--work-tree={folder}")
    ok = (run("git", "init", "-q", str(tmp)) == 0
          and run(*g, "remote", "add", "origin", url) == 0
          # its progress on the window: a first fetch can be gigabytes (obsidian-private)
          and subprocess.run([*g, "fetch", "--progress", "origin"]).returncode == 0
          and run(*g, "remote", "set-head", "origin", "--auto") == 0)
    rc, ref = out(*g, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    branch = ref.strip()[len("origin/"):] if ok and rc == 0 and ref.strip().startswith("origin/") else ""
    ok = (bool(branch)
          and run(*g, "symbolic-ref", "HEAD", f"refs/heads/{branch}") == 0
          and run(*g, "reset", "-q", f"origin/{branch}") == 0
          and run(*g, "branch", "-q", f"--set-upstream-to=origin/{branch}") == 0
          and lfs_pre_push(gd, g))
    if ok and not (folder / ".git").exists():
        os.rename(gd, folder / ".git")
        fit_for_nextcloud(folder)  # every engine entry writes it again before its first git step
    else:
        ok = False
    shutil.rmtree(tmp, ignore_errors=True)
    return ok


def lfs_pre_push(gd: Path, g: tuple[str, ...]) -> bool:
    """LFS's pre-push hook in a repo being attached: without it a new LFS file's pointer would
    reach origin without its object. A git template may have put one there already —
    nixsurfer's does (configuration.nix, programs.git), and `git lfs update` refuses to touch a
    hook it did not write (fired 2026-10-29: the attach was done, and reported failed) — so a
    pre-push that runs `git lfs pre-push` is kept, any other one refuses, and only a repo with
    none gets git-lfs's own."""
    hook = gd / "hooks" / "pre-push"
    if hook.exists():
        try:
            return "git lfs pre-push" in hook.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
    return run(*g, "lfs", "update") == 0 and hook.exists()


def attach_repos() -> int:
    """--attach: every folder Nextcloud brought without its .git whose marker names an origin
    gets one (attach_one), once the client is idle. A folder whose marker names none is logged
    and left. Exit 1 if an attach failed, the client stayed busy, or the tree is not there."""
    if not os.path.ismount(MOUNT):
        console.print(f"[red]{MOUNT} is not mounted[/]")
        return 1
    todo: list[tuple[str, Path, str]] = []
    for bucket in BUCKETS:
        d = REPOS_DIR / bucket
        if not d.is_dir():
            continue
        for sub in sorted(d.iterdir()):
            if sub.name.startswith(".") or not sub.is_dir() or (sub / ".git").exists() or not (sub / MARKER).exists():
                continue
            url = read_origin(sub)
            if url is None:
                logline(f"{bucket}/{sub.name}: no .git, and its {MARKER} names no origin — not attached")
                console.print(f"   [yellow]{bucket}/{sub.name}: its {MARKER} names no origin — not attached[/]")
                continue
            todo.append((bucket, sub, url))
    if not todo:
        console.print("   [dim]nothing to attach[/]")
        return 0
    # The folder must be whole before git reads it: one Nextcloud is still bringing would show its
    # missing files as deletions, and the next sync would commit them. The sync's own gate, here.
    deadline = time.monotonic() + ATTACH_IDLE_WAIT
    while nc_status() != "idle":
        if time.monotonic() > deadline:
            logline(f"attach: Nextcloud not idle after {ATTACH_IDLE_WAIT}s — {len(todo)} folder(s) left for a later run")
            console.print(f"   [yellow]Nextcloud is still syncing — {len(todo)} folder(s) attached at a later sync[/]")
            return 1
        time.sleep(5)
    failed = False
    for bucket, sub, url in todo:
        console.print(f"   attaching {bucket}/{sub.name} to {url} …")
        if attach_one(sub, url):
            logline(f"{bucket}/{sub.name}: attached to {url}")
            console.print(f"   [green]✓ {bucket}/{sub.name} attached[/]")
            continue
        failed = True
        logline(f"{bucket}/{sub.name}: attach to {url} FAILED")
        notify("NC-Repo-Sync: attach failed", f"{bucket}/{sub.name}: could not attach it to {url}.")
        console.print(f"   [red]✗ {bucket}/{sub.name}: the attach failed — see {LOG_FILE}[/]")
    return 1 if failed else 0


def worktree_changes(repo: Repo) -> tuple[list[str], list[str]] | None:
    """`git status` in two lists: the paths a two-way sync commits, and the strays it
    must not — anything added or changed in a .obsidian folder that is not the vault's
    own. A deletion is never a stray. None when git could not be read."""
    rel = vault_root(repo.path).relative_to(repo.path).as_posix()
    own = OBSIDIAN if rel == "." else f"{rel}/{OBSIDIAN}"
    entries = status_entries(repo.path)
    if entries is None:
        return None
    mine: list[str] = []
    strays: list[str] = []
    for xy, path in entries:
        parts = path.split("/")
        stray = (OBSIDIAN in parts and xy.strip() != "D"
                 and "/".join(parts[:parts.index(OBSIDIAN) + 1]) != own)
        (strays if stray else mine).append(path)
    return mine, strays


def report_strays(repo: Repo, strays: list[str]) -> None:
    folders = sorted({"/".join(p.split("/")[:p.split("/").index(OBSIDIAN) + 1]) for p in strays})
    logline(f"{repo.name}: {len(strays)} path(s) in a stray {OBSIDIAN} left out of git:")
    logline("\n".join(strays))
    notify("NC-Repo-Sync: stray .obsidian",
           f"{repo.name}: {', '.join(folders)} is not the vault's own settings folder, so it stays "
           "out of git. A folder was opened as a vault by mistake: delete it once nothing in it is wanted.")


class UI:
    """Bridges sync_one() progress to the live repos table. With `yes` (--yes) every
    question is answered y without being asked."""

    def __init__(self, repos: list[Repo], live: Live, render, yes: bool = False):
        self.repos = repos
        self.live = live
        self.render = render
        self.yes = yes
        self.cur = 0

    def phase(self, text: str) -> None:
        r = self.repos[self.cur]
        r.state, r.detail = "work", text
        self.live.update(self.render())

    def confirm(self, message: str, action: str) -> bool:
        r = self.repos[self.cur]
        r.state, r.detail = "work", message
        self.live.update(self.render())
        if self.yes:
            logline(f"{r.name}: {message} — {action} (--yes)")
            return True
        if not console.is_terminal:
            return False
        self.live.stop()
        ans = confirm_countdown(f"{r.name} — {message}. {action}?", 20)
        self.live.start()
        return ans


def merge_origin(repo: Repo, branch: str, parts: list[str]) -> bool:
    cd, target = str(repo.path), f"origin/{branch}"
    if run("git", "-C", cd, "rev-parse", "--verify", target, log=False) != 0:
        return True
    if run("git", "-C", cd, "merge-base", "--is-ancestor", target, "HEAD", log=False) == 0:
        return True  # origin holds nothing this checkout lacks
    if run("git", "-C", cd, "merge", "--ff-only", target) == 0:
        parts.append("merged")
        return True
    # Diverged: commits here origin lacks (a session's commit that could not be pushed, a note
    # changed on both sides) and commits there this checkout lacks. With two machines committing
    # the vaults that is ordinary, so git merges the two; only a conflict it cannot resolve goes
    # to a branch for a hand.
    if run("git", "-C", cd, "merge", "--no-edit", target) == 0:
        parts.append("merged")
        return True
    run("git", "-C", cd, "merge", "--abort", log=False)
    cb = f"conflict/{branch}-{datetime.now():%Y%m%d-%H%M%S}"
    run("git", "-C", cd, "branch", cb, log=False)
    run("git", "-C", cd, "push", "origin", cb, timeout=PUSH_TIMEOUT)
    notify("NC-Repo-Sync: Conflict", f"{repo.name}: diverged from {target} — pushed {cb} for manual resolution.")
    parts.append("conflict")
    return False


def push_origin(repo: Repo, branch: str, parts: list[str], ui: UI) -> int:
    ui.phase("pushing…")
    if run("git", "-C", str(repo.path), "push", "origin", branch, timeout=PUSH_TIMEOUT) == 0:
        parts.append("pushed")
        return 0
    notify("NC-Repo-Sync: Push Failed", f"{repo.name}: push of {branch} failed (network/auth/timeout).")
    parts.append("push failed")
    return 1


def commit_changes(repo: Repo, ui: UI, attempts: int, delay: int, message: str) -> int:
    """Commit everything but the strays (VAULT_DIR): stage it all, then take the strays
    back out of the index, so they never reach a commit."""
    cd = str(repo.path)
    for _ in range(2):
        run("git", "-C", cd, "add", "-A", log=False)
        seen = worktree_changes(repo)
        if seen is None:
            return 1
        if seen[1] and run("git", "-C", cd, "reset", "-q", "--",
                           *(f":(literal){p}" for p in seen[1]), log=False) != 0:
            return 1
        if run("git", "-C", cd, "diff", "--cached", "--quiet", log=False) == 0:
            return 0
        ui.phase("committing…")
        msg = f"{message} {datetime.now():%Y-%m-%d %H:%M:%S}"
        if retry(lambda: run("git", "-C", cd, "commit", "-m", msg), attempts, delay) != 0:
            return 1
    return 0


def default_branch(repo: Repo) -> str:
    """The branch a mirror tracks: origin's default via refs/remotes/origin/HEAD,
    falling back to main. Clone sets it; `git remote set-head origin -a` repairs
    it if the remote's default ever moves."""
    rc, ref = out("git", "-C", str(repo.path), "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    ref = ref.strip()
    return ref[len("origin/"):] if rc == 0 and ref.startswith("origin/") else "main"


def mirror_one(repo: Repo, ui: UI, attempts: int, delay: int) -> tuple[str, str]:
    """One-way refresh: make the checkout identical to origin's default branch.
    Discarding local state is the contract here, not a failure — but whatever is
    thrown away is logged and notified, so a surprise write into a mirror shows
    up instead of vanishing silently."""
    cd = str(repo.path)
    branch = default_branch(repo)
    if not fit_for_nextcloud(repo.path):  # here, not in the caller: no way into the reset skips it
        return "fail", "could not keep Nextcloud's own files out of git"

    ui.phase("fetching…")
    if retry(lambda: run("git", "-C", cd, "fetch", "--prune", "origin", timeout=FETCH_TIMEOUT),
             attempts, delay) != 0:
        notify("NC-Repo-Sync: Fetch Failed", f"{repo.name}: could not fetch origin.")
        return "fail", "fetch failed"

    target = f"origin/{branch}"
    if run("git", "-C", cd, "rev-parse", "--verify", target, log=False) != 0:
        return "fail", f"no {target}"

    # The marker is excluded from both the dirty count and the clean below: it
    # declares the policy this function is executing, so a marker that has been
    # written but not yet committed must not be counted as cruft and swept away —
    # that would silently revert the repo to two-way on the first mirror run.
    dirty = len(out("git", "-C", cd, "status", "--porcelain",
                    "--", ".", f":(exclude){MARKER}")[1].splitlines())
    head = out("git", "-C", cd, "rev-parse", "HEAD")[1].strip()
    want = out("git", "-C", cd, "rev-parse", target)[1].strip()
    on = out("git", "-C", cd, "symbolic-ref", "--short", "HEAD")[1].strip()
    if not dirty and head == want and on == branch:
        return "ok", "up to date"

    if dirty:
        # A mirror should never be dirty; record exactly what got dropped. This is
        # the tripwire for "something is writing into a repo declared read-only".
        logline(f"{repo.name}: MIRROR discarding {dirty} local change(s):")
        logline(out("git", "-C", cd, "status", "--porcelain",
                    "--", ".", f":(exclude){MARKER}")[1].rstrip())
        notify("NC-Repo-Sync: Mirror Reset",
               f"{repo.name}: discarded {dirty} local change(s) — this repo is a read-only mirror.")

    ui.phase("resetting…")
    if on != branch:
        # -B points the branch at the remote tip and checks it out in one step, so
        # a mirror parked on a stale feature branch heals itself.
        if run("git", "-C", cd, "checkout", "-B", branch, target) != 0:
            return "fail", f"checkout {branch} failed"
    # ALWAYS reset, including right after the checkout above: `checkout -B` moves
    # the branch but CARRIES uncommitted tracked changes across, so on its own it
    # leaves a dirty mirror dirty. Only reset --hard discards them.
    if run("git", "-C", cd, "reset", "--hard", target) != 0:
        return "fail", "reset failed"
    # Untracked leftovers: Nextcloud conflict copies, stray build output. No -x —
    # ignored files stay, so local caches survive.
    run("git", "-C", cd, "clean", "-fd", "-e", MARKER)

    parts = []
    if dirty:
        parts.append(f"discarded {dirty}")
    if on != branch:
        # the branch move already explains the HEAD change; don't also say "+N"
        parts.append(f"was on {on}" if on else "was detached")
    elif head != want:
        ahead = out("git", "-C", cd, "rev-list", "--count", f"{head}..{want}")[1].strip()
        parts.append(f"+{ahead}" if ahead not in ("", "0") else "reset")
    return "ok", " · ".join(parts) or f"@ {branch}"


def sync_one(repo: Repo, ui: UI, attempts: int, delay: int, message: str) -> tuple[str, str]:
    """Dispatch on the repo's declared mode. Returns (outcome, detail) with
    outcome in {ok, skip, fail}."""
    cd = str(repo.path)
    # gc belongs to the threshold-gated repack below, not to git's own triggers.
    run("git", "-C", cd, "config", "gc.auto", "0", log=False)
    run("git", "-C", cd, "config", "maintenance.auto", "false", log=False)
    if repo.mode == "mirror":
        return mirror_one(repo, ui, attempts, delay)
    return twoway_one(repo, ui, attempts, delay, message)


def twoway_one(repo: Repo, ui: UI, attempts: int, delay: int, message: str) -> tuple[str, str]:
    """Reconcile a checkout that is also a working copy: take in what origin already has
    (absorb_origin), commit what is left, merge origin, push. The stash is never touched:
    it holds only what --discard set aside. Returns (outcome, detail) in {ok, skip, fail}."""
    parts: list[str] = []
    cd = str(repo.path)
    if not fit_for_nextcloud(repo.path):  # here, not in the caller: no way into a commit skips it
        return "fail", "could not keep Nextcloud's own files out of git"

    ui.phase("fetching…")
    if retry(lambda: run("git", "-C", cd, "fetch", "origin", timeout=FETCH_TIMEOUT), attempts, delay) != 0:
        notify("NC-Repo-Sync: Fetch Failed", f"{repo.name}: could not fetch origin.")
        return "fail", "fetch failed"

    branch = out("git", "-C", cd, "symbolic-ref", "--short", "HEAD")[1].strip()
    if not branch:
        return "skip", "detached HEAD"
    if branch not in ("main", "develop"):
        logline(f"Skipping {repo.name}: on '{branch}' (not main/develop)")
        return "skip", f"on {branch}"

    ui.phase("taking in origin…")
    ok, took = absorb_origin(repo, branch)
    if not ok:
        notify("NC-Repo-Sync: origin not taken in", f"{repo.name}: could not take in what origin has — nothing committed.")
        return "fail", "origin not taken in"
    if took:
        parts.append(f"took in {took}")

    seen = worktree_changes(repo)
    if seen is None:
        return "fail", "git status failed"
    if seen[1]:
        report_strays(repo, seen[1])
    dirty = len(seen[0])  # files, strays not counted
    has_remote = False
    if run("git", "-C", cd, "rev-parse", "--verify", f"origin/{branch}", log=False) == 0:
        h = out("git", "-C", cd, "rev-parse", "HEAD")[1].strip()
        o = out("git", "-C", cd, "rev-parse", f"origin/{branch}")[1].strip()
        has_remote = h != o

    if not dirty and not has_remote:
        return "ok", " · ".join(parts) or "up to date"

    if dirty:
        question = (f"{dirty} local + remote", "reconcile") if has_remote else (f"{dirty} local change(s)", "commit & push")
        if not ui.confirm(*question):
            return "skip", f"skipped ({question[0]})"
        if commit_changes(repo, ui, attempts, delay, message) != 0:
            return "fail", "commit failed"
        parts.append("committed")

    if has_remote:
        ui.phase("merging…")
        if not merge_origin(repo, branch, parts):
            return "fail", " · ".join(parts)
    pf = push_origin(repo, branch, parts, ui)
    return ("ok" if pf == 0 else "fail"), " · ".join(parts)


_GLYPH = {"pending": ("☐", "dim"), "ok": ("☑", "green"), "skip": ("⏭", "dim"), "fail": ("☒", "red")}


def repos_panel(repos: list[Repo], spin: Spinner, final: bool = False) -> Panel:
    t = Table.grid(padding=(0, 2))
    t.add_column(width=1)
    t.add_column()
    t.add_column()
    t.add_column()
    for r in repos:
        g = spin if r.state == "work" else Text(_GLYPH[r.state][0], style=_GLYPH[r.state][1])
        t.add_row(g, Text(f"{BUCKETS[r.host]} {r.name}"),
                  Text(r.mode, style="dim cyan" if r.mode == "mirror" else "dim magenta"),
                  Text(r.detail, style="dim"))
    done = sum(1 for r in repos if r.state in ("ok", "skip", "fail"))
    bar = ProgressBar(total=len(repos), completed=done, width=26, complete_style="green")
    foot = Table.grid(padding=(0, 2))
    foot.add_column()
    foot.add_column()
    foot.add_row(bar, Text(f"{done}/{len(repos)}", style="dim"))
    border = _border([r.state for r in repos]) if final else "cyan"
    return Panel(Group(t, Text(""), foot), title="[bold]repos[/]", title_align="left",
                 border_style=border, padding=(0, 1))


def header(mode: str, scope: list[str]) -> Panel:
    """Full-width, centred banner with a single accent colour and a mode badge — and,
    on a run --repo scoped, the repos it is limited to."""
    boot = mode == "boot"
    color = "#5fafff" if boot else "#ff8700"
    title = Text("nc-repo-sync", style=f"bold {color}")
    badge = Text(f" {'● boot' if boot else '⏻ shutdown'} ",
                 style="bold black on green" if boot else "bold black on red")
    lines = [Align.center(title), Align.center(badge)]
    if scope:
        lines.append(Align.center(Text(" · ".join(scope), style="dim")))
    return Panel(Group(*lines), box=box.HEAVY, border_style=color, padding=(1, 2))


# ── main ─────────────────────────────────────────────────────────────────────
def main() -> None:
    ap = argparse.ArgumentParser(
        prog="nc-repo-sync",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Boot/shutdown git sync for repos that live inside the Nextcloud-synced tree.\n"
            "git ops (fetch/merge/commit/push) run while Nextcloud stays live — .git is\n"
            "excluded from Nextcloud sync, so the two never interfere. A threshold-gated\n"
            "repack keeps loose objects packed for HDD health (boot only). Repos are\n"
            "discovered under repositories/{github,gitlab,forge}/<repo>, each with its own\n"
            "origin. A repo is a one-way MIRROR by default (fetch and hard-reset onto\n"
            "origin's default branch, discarding local state). Trees that are written\n"
            "through Nextcloud opt out with a committed .nc-repo-sync marker at their root\n"
            "containing 'two-way' (commit, merge and push)."),
        epilog=(
            "examples:\n"
            "  nc-repo-sync                  boot sync (gate, sync, repack)\n"
            "  nc-repo-sync --mode shutdown  sync, wait for idle; report ok/fail\n"
            "                                (poweroff-orchestrator powers off — this no longer does)\n"
            "  nc-repo-sync --repo research-de --yes\n"
            "                                one repo, committing without asking (a vault session)\n"
            "  nc-repo-sync --vaults         the vaults, as obsidian-vault lists them\n"
            "  nc-repo-sync --repo research-de --discard\n"
            "                                back to origin's last commit, the changes set aside (git stash)\n"
            "  nc-repo-sync --repo research-de --changes\n"
            "                                its own changes, what origin has taken in first (JSON)\n"
            "  nc-repo-sync --attach         a .git for each folder Nextcloud brought without one\n"),
    )
    ap.add_argument("--mode", choices=["boot", "shutdown"], default="boot",
                    help="boot: gate and sync at login, then repack over threshold "
                         "(default); shutdown: sync, wait for idle, report ready to power off "
                         "(poweroff-orchestrator does the power off)")
    ap.add_argument("--repo", action="append", default=[], metavar="NAME",
                    help="sync only this repo — its folder name, or bucket/name where two "
                         "buckets share one; repeatable. Only the named repos' hosts are gated, "
                         "and a name that matches no repo, or several, is refused")
    ap.add_argument("--yes", action="store_true",
                    help="commit and reconcile two-way repos without asking (a vault "
                         "session's sync — obsidian-vault, ADR 0010)")
    ap.add_argument("--message", default=COMMIT_MESSAGE, metavar="TEXT",
                    help=f"a two-way commit's message, before its timestamp (default: "
                         f"{COMMIT_MESSAGE!r})")
    ap.add_argument("--vaults", action="store_true",
                    help="print the vaults — the two-way repos — and the folder Obsidian opens "
                         "in each, as JSON, and exit without syncing")
    ap.add_argument("--discard", action="store_true",
                    help="with --repo: put those two-way repos back to origin's last commit, the "
                         "changes set aside in git stash, and exit without syncing (a vault "
                         "session's n at close)")
    ap.add_argument("--changes", action="store_true",
                    help="with --repo: fetch those two-way repos, take in what origin already "
                         "has, and print their own changes as JSON, without syncing (what a vault "
                         "session's close lists)")
    ap.add_argument("--attach", action="store_true",
                    help="give each folder Nextcloud brought without its .git one from the origin "
                         "its marker names, the files left as they are, and exit")
    args = ap.parse_args()
    plain = not (args.yes or args.vaults or args.message != COMMIT_MESSAGE)
    if args.discard and not (args.repo and plain and not args.changes and not args.attach):
        ap.error("--discard takes --repo, and nothing else: it never discards the whole tree")
    if args.changes and not (args.repo and plain and not args.attach):
        ap.error("--changes takes --repo, and nothing else")
    if args.attach and not (plain and not args.repo):
        ap.error("--attach takes nothing else")

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if args.vaults:
        print_vaults()
    if args.attach:
        acquire_lock()
        sys.exit(attach_repos())
    if args.discard:
        acquire_lock()
        sys.exit(discard_repos(select_repos(discover(), args.repo)))
    if args.changes:
        acquire_lock()
        print_changes(select_repos(discover(), args.repo))
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: sys.exit(1))

    mode = args.mode
    if mode == "shutdown":
        # nc_to matches boot (1200): Nextcloud is stopped after the boot sync, so the
        # shutdown window cold-starts it and must allow for the full startup rescan.
        gate_to, gate_iv, nc_to, nc_poll, tries, delay = 30, 3, 1200, 5, 2, 3
    else:
        # nc_poll 2 is safe: the client reports SYNCING from its start until its first
        # sync run ends, so a quick poll cannot pass the gate before mobile changes are in.
        gate_to, gate_iv, nc_to, nc_poll, tries, delay = 120, 5, 1200, 2, 3, 5

    console.print(header(mode, args.repo))

    # shutdown's abort window lives in poweroff-orchestrator (ADR 0003). Nextcloud
    # is always-on now, but make sure it's actually up before the idle gate waits
    # on it (start it only if it isn't running).
    if mode == "shutdown" and not nc_running():
        start_nextcloud()

    acquire_lock()
    spin = Spinner("dots", style="cyan")
    repos = discover()  # /mnt is a permanent mount, so this is reliable at start
    if args.repo:
        repos = select_repos(repos, args.repo)

    # Build the full gate list up front: every gate shows immediately (throbbing),
    # then clears one by one.
    gates: list = [["mount", "queued", "pending"]]
    mount_i = 0
    # Gate every DISTINCT origin host actually in use rather than one sample per
    # bucket: a bucket is a filing drawer, so a misfiled repo — or a bucket caught
    # mid-migration between two instances — would otherwise leave its host
    # ungated, and the sync walks into per-repo fetch timeouts instead of failing
    # fast at the gate.
    host_gates = []  # (row index, hostname)
    seen: set = set()
    for r in repos:
        rhost = remote_host(out("git", "-C", str(r.path), "remote", "get-url", "origin")[1].strip())
        if not rhost:
            logline(f"{r.name}: no origin URL — not gated")
            continue
        if rhost not in seen:
            seen.add(rhost)
            gates.append([rhost, "queued", "pending"])
            host_gates.append((len(gates) - 1, rhost))
    nc_i = -1
    if repos:
        gates.append(["nextcloud", "queued", "pending"])
        nc_i = len(gates) - 1

    glive = Live(step_panel(gates, spin, "gates"), console=console,
                 refresh_per_second=12.5, transient=True)
    glive.start()

    def gate_fail(msg: str) -> None:
        glive.stop()
        console.print(step_panel(gates, spin, "gates", final=True))
        abort(msg)

    if not run_gate(gates, mount_i, glive, spin, MOUNT,
                    lambda: os.path.ismount(MOUNT), gate_to, gate_iv):
        gate_fail(f"mount {MOUNT} unavailable after {gate_to}s")

    for ri, rhost in host_gates:
        if not run_gate(gates, ri, glive, spin, rhost,
                        lambda h=rhost: reachable(h), gate_to, gate_iv):
            gate_fail(f"{rhost} unreachable after {gate_to}s")

    if repos and not run_gate(gates, nc_i, glive, spin, "idle",
                              lambda: nc_status() == "idle", nc_to, nc_poll,
                              detail_fn=lambda: nc_detail() or "syncing"):
        gate_fail(f"Nextcloud not idle after {nc_to}s")

    glive.stop()
    console.print(step_panel(gates, spin, "gates", final=True))

    if not repos:
        console.print(_box(Text("no repositories — nothing to sync", style="dim"), "repos", "dim"))
        if mode == "shutdown":
            # report ok/fail; poweroff-orchestrator owns the power off (ADR 0003)
            if not wait_nc_idle(nc_to, nc_poll):
                notify("NC-Repo-Sync", "Nextcloud did not finish uploading.")
                console.print(_box(Text("✗ Nextcloud didn't finish uploading", style="red"), "shutdown", "red"))
                sys.exit(1)
            console.print(_box(Text("✓ synced — ready to power off", style="green"), "shutdown", "green"))
            sys.exit(0)
        return

    # repos — live dashboard
    console.print("")
    spin = Spinner("dots", style="cyan")
    live = Live(repos_panel(repos, spin), console=console, refresh_per_second=12.5, transient=True)
    live.start()
    ui = UI(repos, live, lambda: repos_panel(repos, spin), yes=args.yes)
    failed = False
    n_ok = n_skip = n_fail = 0
    repack: list[Repo] = []
    for i, r in enumerate(repos):
        ui.cur = i
        outcome, detail = sync_one(r, ui, tries, delay, args.message)
        m = re.search(r"^count: (\d+)", out("git", "-C", str(r.path), "count-objects", "-v")[1], re.M)
        r.loose = int(m.group(1)) if m else 0
        note = f"{r.loose} loose ⚠" if r.loose >= LOOSE_THRESHOLD else f"{r.loose} loose"
        if r.loose >= LOOSE_THRESHOLD:
            repack.append(r)
            logline(f"{r.name}: {r.loose} loose >= {LOOSE_THRESHOLD} -> queued for repack")
        r.state, r.detail = outcome, f"{detail} · {note}"
        n_fail += outcome == "fail"
        n_skip += outcome == "skip"
        n_ok += outcome == "ok"
        failed = failed or outcome == "fail"
        live.update(repos_panel(repos, spin))
    live.stop()
    console.print(repos_panel(repos, spin, final=True))

    # maintenance — boot only, threshold-gated repack. .git no longer syncs, so the
    # gc runs with Nextcloud live (it's ioniced and yields the HDD to the repack).
    if mode == "boot" and not failed and repack:
        console.print("")
        title = f"maintenance · {len(repack)} repo(s) over {LOOSE_THRESHOLD} loose"
        maint: list = []
        mlive = Live(step_panel(maint, spin, title), console=console,
                     refresh_per_second=12.5, transient=True)
        mlive.start()
        for r in repack:
            if maint_step(maint, mlive, spin, title, f"gc {r.name}",
                          lambda r=r: run("git", "-C", str(r.path), "gc")) != 0:
                failed = True
        mlive.stop()
        console.print(step_panel(maint, spin, title, final=True))

    parts = [f"[green]✓ {n_ok} synced[/]"]
    if n_skip:
        parts.append(f"[dim]⏭ {n_skip} skipped[/]")
    if n_fail:
        parts.append(f"[red]✗ {n_fail} failed[/]")
    console.print("")
    console.print(_box("   ".join(parts), "summary", "red" if n_fail else "green"))
    logline(f"Done: {n_ok} ok, {n_skip} skipped, {n_fail} failed (mode={mode})")

    # tail. poweroff-orchestrator owns the abort window, the power off, and the
    # hold-on-failure (ADR 0003): shutdown mode just reports the sync result via
    # its exit code — 0 = ready to power off, nonzero = do not.
    if mode == "shutdown":
        if failed:
            notify("NC-Repo-Sync", "Sync had failures — not safe to power off.")
            console.print(_box(Text("✗ sync had failures", style="red"), "shutdown", "red"))
            sys.exit(1)
        console.print("")
        # If a merge wrote new files into the working tree, the client hasn't
        # necessarily noticed them yet and still reports a stale 'idle' — give
        # it a grace window and require sustained idle so the upload actually
        # happens before power off. No merge → nothing new since gate #1, so
        # the quick single check stays.
        merged = any("merged" in r.detail for r in repos)
        if not wait_nc_idle(nc_to, nc_poll, title="shutdown sync",
                            grace=10 if merged else 0, stable=2 if merged else 1):
            notify("NC-Repo-Sync", "Nextcloud did not finish uploading — not safe to power off.")
            console.print(_box(Text("✗ Nextcloud didn't finish uploading", style="red"), "shutdown", "red"))
            sys.exit(1)
        console.print(_box(Text("✓ all synced — ready to power off", style="green"), "shutdown", "green"))
        logline("Sync complete; ready to power off.")
        sys.exit(0)
    else:
        if failed:
            hold_console("[red]Sync had failures.[/]")
            sys.exit(1)


if __name__ == "__main__":
    main()
