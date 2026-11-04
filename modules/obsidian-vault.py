"""obsidian-vault — Obsidian in vault sessions: a vault is synced before it opens and
committed when Obsidian closes (ADR 0010).

  obsidian-vault entries        one launcher entry per vault (at login, and after each sync)
  obsidian-vault open VAULT     sync VAULT, then open it in the session — what each vault's
                                launcher entry runs in kitty (obsidian-vault-start)
  obsidian-vault launch [URI]   plain Obsidian and obsidian:// links (obsidian.desktop):
                                join the session, or start one, picking no vault
  obsidian-vault code-cache BIN obsidian-session.service's ExecStartPre: Obsidian's code cache
                                goes when BIN, the Obsidian the unit starts, is another build
  obsidian-vault close          obsidian-session.service's ExecStopPost: commit and push the
                                vaults picked during the session that just ended
  obsidian-vault commit VAULT…  close's window: each vault's changes listed and a 10 s question —
                                y, Enter or nothing commits and pushes them, n discards them
                                (nc-repo-sync --discard: set aside in git stash); its exit code
                                is left for close

The vaults are nc-repo-sync's two-way repos (`nc-repo-sync --vaults`); a vault is its repo's
vault/ folder, or the repo itself when it has none. The sync before and the commit after are
SYNC for those vaults alone (vault-sync --repo … --yes): it opens the store when it is closed
(a touch), attaches a vault Nextcloud brought without its .git, and commits without asking.

Obsidian runs only as obsidian-session.service, so whatever ends it — the last window closed,
a crash, a kill — runs `close`. Obsidian is one process for all its windows: a second start
hands its URI to the first and exits, and the app quits with its last window. A session
therefore ends when all of Obsidian does, and the vaults picked during it are committed then;
a vault Obsidian restores, or opens from its own switcher, is not picked. A pick during a
session reaches it through obsidian-cli, Obsidian's own client for its socket, which fails
instead of starting an Obsidian of its own. A vault is opened by its ID in Obsidian's
registry, never by name: Obsidian matches a name against the folder's name, and every
campaign vault's folder is named `vault`. A vault Obsidian has not seen is added to the
registry while Obsidian is closed, the only time it reads the file.

Before each start the unit runs `code-cache`: the scripts Electron compiled are kept only
for the build that compiled them, because V8 alone cannot tell two builds of one V8 apart.

The changes listed at close are the vault's own: nc-repo-sync --changes fetches origin first
and takes in what it already has, because another machine's commit reaches this tree through
Nextcloud before its git does. When origin is out of reach nothing is asked, committed or
discarded — the vault waits for the next sync.

Exit codes: 0 done · 1 failed, refused or cancelled (the window or the log says why). close
exits with the commit's own code, so a session whose commit failed leaves the unit failed.

A COPY OF THIS FILE runs on NixMain: github.com/TraceKotae/TracesZaneyOS,
modules/home/obsidian-vault.py. Both machines open and commit the same vaults, so a fix made here
may be needed there too, and a fix made there may be needed here: change both, never one.
The copies differ only in the machine block below and in the comments that name each
machine's own tools; compare them first:
  diff <zaneyos clone>/modules/home/obsidian-vault.py <this clone>/modules/obsidian-vault.py
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import secrets
import select
import shutil
import socket
import subprocess
import sys
import termios
import time
import tty
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.progress_bar import ProgressBar
from rich.table import Table
from rich.text import Text

# ── this machine ── the NixMain copy differs from this file here (see the top) ──
# The sync before a vault opens and the commit after it closes: vault-sync for the vaults
# named — the credential store if it is closed (a touch), the attach of a vault Nextcloud
# brought without its .git, nc-repo-sync, the launcher entries (modules/obsidian-vault.nix).
# Exit 2: the store stayed closed (no key), so nothing ran.
SYNC = ("vault-sync",)
# ── end of this machine ──
UNIT = "obsidian-session.service"
HOME = Path.home()
RUN_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "obsidian-vault"
SESSION = RUN_DIR / "session"      # the vaults picked during the running session, one a line
START_ENV = RUN_DIR / "start.env"  # the unit's EnvironmentFile: the URI Obsidian starts with
RECEIPT = RUN_DIR / "commit.rc"    # the commit window's exit code — kitty does not pass it on
LOCK = RUN_DIR / "lock"            # the three files above change only under this lock
REGISTRY = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "obsidian" / "obsidian.json"
APPS = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share") / "applications"
ENTRY = "obsidian-vault-"          # applications/obsidian-vault-<vault>.desktop is ours
LOG = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "obsidian-vault" / "sessions.log"
CODE_CACHE = REGISTRY.parent / "Code Cache"    # the scripts Obsidian's Electron compiled (V8's code cache)
CACHE_BUILD = LOG.parent / "code-cache-build"  # the Obsidian build CODE_CACHE was compiled by
# Obsidian's own processes: Electron started on Obsidian's app.asar, its flags before it — Chromium
# moves its switches first (measured: the session's main process reads `…/electron
# --ozone-platform=wayland … …/share/obsidian/app.asar`). Anchored on Electron, because a bare
# `pgrep -f` of the path also matches any shell whose command line merely names it.
OBSIDIAN_PROC = r"^[^ ]*/electron .*/share/obsidian/app\.asar( |$)"
SAFE = re.compile(r"[A-Za-z0-9._-]+")  # a vault name an Exec line carries as it is
BUSY = ("activating", "deactivating", "reloading")
DECIDE_SECS = 10                   # the question at close: y unless n comes first (Daniel)
SHOWN = 12                         # changes listed above it; the rest are counted
ACCENT = "#a882ff"                 # Obsidian's purple
# The launcher's names; a vault without one shows its repo's name. obsidianai's rooms call the
# shared vaults the same (manamesh: app/obsidianai/config/vault-profiles.yaml).
NAMES = {
    "obsidianbuddy": "Daily",
    "avernus-dm-vault": "DM Avernus",
    "descent-into-avernus": "Descent into Avernus",
    "manamesh-vault": "Manamesh Vault",
    "meeting-minutes": "Meeting Minutes",
    "research-de": "Research DE",
    "pirate-campaign": "Pirate Campaign",
    "obsidian-private": "Private",
}

console = Console()


# ── primitives ───────────────────────────────────────────────────────────────
def logline(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")


def run(*cmd: str) -> int:
    """Run cmd on this terminal; return its exit code."""
    try:
        return subprocess.run(cmd).returncode
    except FileNotFoundError:
        console.print(f"   [red]not found on PATH: {cmd[0]}[/]")
        return 127


def out(*cmd: str) -> tuple[int, str, str]:
    """Run cmd; return (exit code, stdout, stderr)."""
    try:
        p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"not found on PATH: {cmd[0]}"


def notify(title: str, body: str) -> None:
    subprocess.run(["notify-send", "--app-name=Obsidian vault", "--urgency=critical",
                    "--icon=obsidian", title, body],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def header(badge: str) -> Panel:
    return Panel(Group(Align.center(Text("obsidian-vault", style=f"bold {ACCENT}")),
                       Align.center(Text(f" ● {badge} ", style=f"bold black on {ACCENT}"))),
                 box=box.HEAVY, border_style=ACCENT, padding=(1, 2))


def say(text: str, border: str) -> None:
    console.print(Panel(Text.from_markup(text), title="[bold]vault[/]", title_align="left",
                        border_style=border, padding=(0, 1)))


def hold() -> None:
    if sys.stdin.isatty():
        try:
            console.input("   [dim]Press Enter to close…[/]")
        except EOFError:
            pass


def ask(question: str) -> bool:
    """One key, no Enter: y is yes, any other key no."""
    if not sys.stdin.isatty():
        return False
    console.print(f"   {question} [bold yellow][y/N][/] ", end="")
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        ch = os.read(fd, 1).decode(errors="ignore").lower()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    console.print(ch if ch.isprintable() else "")
    return ch == "y"


# ── vaults ───────────────────────────────────────────────────────────────────
@dataclass
class Vault:
    name: str   # the repo's folder name, which --repo and the entries use
    root: Path  # the folder Obsidian opens
    repo: Path  # the repo it is in

    @property
    def title(self) -> str:
        return NAMES.get(self.name, self.name)


def vaults() -> dict[str, Vault] | None:
    """nc-repo-sync's vaults by name. None when it could not list them — its mount absent,
    say — which is never the same as having none."""
    rc, o, e = out("nc-repo-sync", "--vaults")
    try:
        if rc == 0:
            return {v["name"]: Vault(v["name"], Path(v["root"]), Path(v["repo"])) for v in json.loads(o)}
    except (ValueError, KeyError, TypeError) as err:
        e = f"unreadable output: {err}"
    console.print(f"   [red]nc-repo-sync --vaults failed (exit {rc}): {e.strip()}[/]")
    return None


# ── Obsidian's registry ──────────────────────────────────────────────────────
def registry() -> dict | None:
    """obsidian.json: Obsidian's vaults by ID, beside its settings. None if unreadable."""
    try:
        reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as err:
        console.print(f"   [red]{REGISTRY} unreadable: {err}[/]")
        return None
    if not isinstance(reg, dict):
        console.print(f"   [red]{REGISTRY} holds no settings object[/]")
        return None
    return reg


def vault_id(reg: dict, root: Path) -> str | None:
    for vid, v in (reg.get("vaults") or {}).items():
        if isinstance(v, dict) and os.path.normpath(str(v.get("path", ""))) == str(root):
            return vid
    return None


def register(reg: dict, root: Path) -> str:
    """Add the vault under an ID such as Obsidian mints, 16 hex digits — only while Obsidian
    is closed: it reads the file at its start and writes back what it holds."""
    known = reg.setdefault("vaults", {})
    vid = secrets.token_hex(8)
    while vid in known:
        vid = secrets.token_hex(8)
    known[vid] = {"path": str(root), "ts": int(time.time() * 1000)}
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY.with_name(f".{REGISTRY.name}.obsidian-vault")
    tmp.write_text(json.dumps(reg), encoding="utf-8")
    os.replace(tmp, REGISTRY)
    return vid


# ── the session ──────────────────────────────────────────────────────────────
@contextmanager
def locked():
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def picked() -> list[str]:
    try:
        return SESSION.read_text(encoding="utf-8").split()
    except FileNotFoundError:
        return []


def unit_state() -> str:
    """The session unit's ActiveState, once systemd shows it knows the unit — a name it
    does not know answers `inactive` too."""
    rc, o, _ = out("systemctl", "--user", "show", "-p", "LoadState", "-p", "ActiveState", UNIT)
    props = dict(line.split("=", 1) for line in o.splitlines() if "=" in line)
    if rc != 0 or props.get("LoadState") != "loaded":
        return "missing"
    return props.get("ActiveState", "unknown")


def obsidian_running() -> bool:
    return subprocess.run(["pgrep", "-u", str(os.getuid()), "-f", OBSIDIAN_PROC],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def settled() -> str:
    """The unit's state once it is neither starting nor stopping: a closing session keeps
    its unit stopping while its commit window is open."""
    state = unit_state()
    if state in BUSY:
        if sys.stdout.isatty():
            console.print(f"   [{ACCENT}]the last session is still committing — waiting for its window to close…[/]")
        while state in BUSY:
            time.sleep(0.5)
            state = unit_state()
    return state


def hand_over(uri: str | None) -> tuple[bool, str]:
    """Give the running Obsidian a URI — none: its vault chooser — through obsidian-cli,
    which fails instead of starting an Obsidian of its own."""
    rc, o, e = out("obsidian-cli", *([uri] if uri else []))
    said = (o + e).strip()
    logline(f"obsidian-cli {uri or ''}: exit {rc}: {said}")
    return rc == 0, said


def into_session(name: str | None, uri: str | None) -> tuple[bool, str]:
    """Open `uri` in the session: hand it to the running one, or start one. `name` is the
    vault picked, or None — a plain start or a link picks nothing."""
    state = unit_state()
    if state == "missing":
        return False, f"{UNIT} is not installed"
    if state == "active":
        if name:
            with locked():
                if name not in picked():
                    with SESSION.open("a", encoding="utf-8") as f:
                        f.write(f"{name}\n")
        ok, said = hand_over(uri)
        if ok:
            return True, "handed to the running Obsidian"
        if unit_state() == "active":
            return False, f"the running Obsidian did not take it: {said}"
        # the session ended in between: a new one below
    settled()
    if obsidian_running():
        return False, ("Obsidian is running outside a vault session (started before the session "
                       "existed) — close it, then try again")
    with locked():
        SESSION.write_text(f"{name}\n" if name else "", encoding="utf-8")
        START_ENV.write_text(f"OBSIDIAN_URI={uri or ''}\n", encoding="utf-8")
    rc, o, e = out("systemctl", "--user", "start", UNIT)
    if rc != 0:
        return False, f"systemctl --user start {UNIT}: exit {rc}: {(o + e).strip()}"
    return True, "Obsidian started"


def local_changes(v: Vault) -> tuple[bool, list[str]] | None:
    """The vault's own changes, as `git status` lists them once nc-repo-sync has fetched origin
    and taken in what it already has: (fetched, changes). Not fetched: origin was out of reach,
    and another machine's commits may be among them. None if they could not be read."""
    _, o, _ = out("nc-repo-sync", "--changes", "--repo", v.name)
    try:
        item = json.loads(o.strip().splitlines()[-1])[0]
        if item["name"] == v.name and isinstance(item["changes"], list):
            return bool(item["fetched"]), [str(c) for c in item["changes"]]
    except (ValueError, IndexError, KeyError, TypeError):
        pass
    return None


def commit_or_discard(v: Vault, changes: list[str]) -> bool:
    """List a vault's changes and ask, one key and no Enter: y, Enter — or nothing for
    DECIDE_SECS — commits them; n discards them. True to commit. Off a terminal there is
    no one to ask, and they are committed."""
    more = len(changes) - SHOWN
    lines = changes[:SHOWN] + ([f"… and {more} more"] if more > 0 else [])
    say(f"[bold]{v.title}[/] — {len(changes)} change(s):\n" + "\n".join(f"  {c}" for c in lines), ACCENT)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return True
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    keep = True
    try:
        with Live(console=console, refresh_per_second=12.5, transient=True) as live:
            end = time.monotonic() + DECIDE_SECS
            while (left := end - time.monotonic()) > 0:
                row = Table.grid(padding=(0, 2))
                for _ in range(4):
                    row.add_column()
                row.add_row(Text("  Commit and push?", style="bold"), Text("[Y/n]", style="bold yellow"),
                            ProgressBar(total=DECIDE_SECS, completed=DECIDE_SECS - left, width=16,
                                        complete_style="yellow"),
                            Text(f"{int(left) + 1}s · n discards them", style="dim"))
                live.update(row)
                if select.select([sys.stdin], [], [], min(0.15, left))[0]:
                    ch = os.read(fd, 1).decode(errors="ignore").lower()
                    if ch in ("y", "\r", "\n"):
                        break
                    if ch == "n":
                        keep = False
                        break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    console.print("   [green]→ commit and push[/]" if keep else "   [yellow]→ discard: set aside in git stash[/]")
    return keep


def desktop_up() -> bool:
    """A window can still open: the machine is not shutting down and the graphical session
    is up. A session that ends with the desktop leaves its vaults to the next sync instead
    of holding a logout or a power-off up."""
    if out("systemctl", "is-system-running")[1].strip() == "stopping":
        return False
    return out("systemctl", "--user", "is-active", "graphical-session.target")[1].strip() == "active"


# ── commands ─────────────────────────────────────────────────────────────────
def desktop_entry(v: Vault) -> str:
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        f"Name=Vault · {v.title}",
        "GenericName=Obsidian vault",
        f"Comment=Sync {v.title}, open it in Obsidian, commit it when Obsidian closes",
        "Icon=obsidian",
        f"Exec=obsidian-vault-start {v.name}",
        "Terminal=false",
        "Categories=Office;",
        "",
    ])


def cmd_entries() -> int:
    """One launcher entry per vault in the user's applications folder; the entry of a vault
    that is gone goes too. Static output: the boot orchestrator captures it."""
    found = vaults()
    if found is None:
        return 1
    want: dict[str, Vault] = {}
    for v in sorted(found.values(), key=lambda x: x.title):
        if SAFE.fullmatch(v.name):
            want[f"{ENTRY}{v.name}.desktop"] = v
        else:
            console.print(f"   [yellow]no entry for {v.name!r}: not a name an Exec line carries as it is[/]")
    APPS.mkdir(parents=True, exist_ok=True)
    changed = []
    for fname, v in want.items():
        text = desktop_entry(v)
        try:
            if (APPS / fname).read_text(encoding="utf-8") == text:
                continue
        except OSError:
            pass
        tmp = APPS / f".{fname}.tmp"
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, APPS / fname)
        changed.append(f"+{v.name}")
    for p in APPS.glob(f"{ENTRY}*.desktop"):
        if p.name not in want:
            p.unlink()
            changed.append(f"-{p.name[len(ENTRY):-len('.desktop')]}")
    titles = ", ".join(v.title for v in want.values())
    console.print(f"   {len(want)} vault(s): {titles}" + (f"   [dim]{' '.join(changed)}[/]" if changed else ""))
    return 0


def cmd_open(name: str) -> int:
    console.print(header("open"))
    found = vaults()
    v = found.get(name) if found else None
    if v is None:
        if found is not None:
            say(f"[red]no vault named {name!r}[/] — the vaults are {', '.join(sorted(found)) or 'none'}", "red")
        hold()
        return 1
    with locked():
        joined = unit_state() == "active" and name in picked()
    if joined:
        console.print(f"   {v.title} is in this session already — bringing it forward")
    else:
        # SYNC for this vault alone: the store if it is closed, the attach, the sync;
        # what came in through Nextcloud is committed without asking (ADR 0010)
        rc = run(*SYNC, "--repo", name, "--yes")
        if rc != 0:
            why = "was skipped" if rc == 2 else "did not finish"
            logline(f"{name}: the sync {why} (exit {rc})")
            if not ask(f"The sync of {v.title} {why}. Open it anyway?"):
                return 1
    reg = registry()
    if reg is None:
        hold()
        return 1
    vid = vault_id(reg, v.root)
    if vid is None:
        if obsidian_running():
            say(f"Obsidian has not opened [bold]{v.title}[/] on this machine, and it learns a new "
                "vault only while it is closed. Close Obsidian, then pick the vault again.", "yellow")
            hold()
            return 1
        vid = register(reg, v.root)
        logline(f"{name}: added to Obsidian's registry as {vid} ({v.root})")
    ok, what = into_session(name, f"obsidian://open?vault={vid}")
    logline(f"open {name}: {what}")
    if not ok:
        say(f"[red]{v.title} did not open[/] — {what}", "red")
        hold()
        return 1
    say(f"[green]✓ {v.title}[/] — {what}. It is committed and pushed when Obsidian closes.", "green")
    time.sleep(2)
    return 0


def cmd_launch(uri: str | None) -> int:
    """Plain Obsidian and obsidian:// links: into the session, picking no vault. An Obsidian
    already running outside a session takes the link as it always did."""
    if unit_state() != "active" and obsidian_running():
        ok, what = hand_over(uri)
    else:
        ok, what = into_session(None, uri)
    logline(f"launch {uri or '(no URI)'}: {what}")
    if not ok:
        notify("Obsidian did not open", what)
        return 1
    return 0


def cmd_code_cache(obsidian: str) -> int:
    """ExecStartPre of obsidian-session.service: Obsidian's code cache goes when the build about
    to start is not the one that compiled it. Electron keeps the scripts V8 compiled in
    CODE_CACHE, and V8 checks only its own version and flags before it runs one. Electron
    43.7.11 and 43.8.3 share both, so on 2026-11-04 the cache 43.7.11 had written ran under
    43.8.3, Obsidian drew nothing, and its window stayed grey (zaneyos ADR 0010, amended). The
    build is the store path `obsidian` resolves to — Obsidian's package, whose wrapper names its
    Electron — and CACHE_BUILD holds the one the cache was compiled by. One not recorded counts
    as another: a clear costs only a slower start. A clear that fails refuses the start: the
    unit fails, and the notification says why."""
    build = os.path.realpath(obsidian)
    if not os.path.isfile(build):
        msg = f"{obsidian}: no such file — the session's Obsidian is missing"
        print(msg, file=sys.stderr)  # the unit's journal
        notify("Obsidian did not start", msg)
        logline(msg)
        return 1
    try:
        was = CACHE_BUILD.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        was = "not recorded"
    except OSError as err:
        was = f"unreadable: {err}"
    if was == build:
        return 0
    had = CODE_CACHE.exists()
    try:
        if had:
            shutil.rmtree(CODE_CACHE)
        CACHE_BUILD.parent.mkdir(parents=True, exist_ok=True)
        CACHE_BUILD.write_text(f"{build}\n", encoding="utf-8")
    except OSError as err:
        msg = f"Obsidian's code cache was not cleared for {build}: {err}"
        print(msg, file=sys.stderr)  # the unit's journal
        notify("Obsidian did not start", msg)
        logline(msg)
        return 1
    msg = f"Obsidian is {build} (was {was}): " + ("its code cache cleared" if had else "it had no code cache")
    print(msg)
    logline(msg)
    return 0


def cmd_close() -> int:
    """ExecStopPost of obsidian-session.service: the session is over. Commit and push the
    vaults picked during it, in a window of their own."""
    with locked():
        names = picked()
        for p in (SESSION, START_ENV, RECEIPT):
            p.unlink(missing_ok=True)
    end = " ".join(f"{k}={os.environ.get(k, '?')}" for k in ("SERVICE_RESULT", "EXIT_CODE", "EXIT_STATUS"))
    msgs = [f"session ended ({end}); picked: {' '.join(names) or 'none'}"]
    rc = 0
    if names and not desktop_up():
        msgs.append(f"the desktop is going away — {' '.join(names)} left for the next sync")
    elif names:
        kitty = run("kitty", "--title", "Obsidian vault · commit", "--override", "window_padding_width=20",
                    "-e", "obsidian-vault", "commit", *names)
        try:
            rc = int(RECEIPT.read_text().strip())
            msgs.append(f"the commit window for {' '.join(names)}: exit {rc}")
        except (OSError, ValueError):
            rc = 1
            msgs.append(f"the commit window did not run (kitty exit {kitty}) — {' '.join(names)} left for the next sync")
            notify("Obsidian session not committed", msgs[-1])
        RECEIPT.unlink(missing_ok=True)
    for m in msgs:
        print(m)  # the unit's journal
        logline(m)
    return rc


def cmd_commit(names: list[str]) -> int:
    """close's window. Each picked vault with changes lists them and asks (commit_or_discard);
    the ones answered n are discarded by nc-repo-sync, and the rest — the vaults without
    changes too, which take what origin has — go through SYNC, committed as the session. A
    vault whose origin is out of reach is neither asked nor touched: it waits for the next
    sync. The exit code is left in RECEIPT for close."""
    console.print(header("commit"))
    found = vaults() or {}
    keep: list[str] = []
    drop: list[str] = []
    rc = 0
    for n in names:
        v = found.get(n)
        seen = local_changes(v) if v else None
        if v and seen is None:
            console.print(f"   [yellow]{v.title}: its changes could not be read — committing as it is[/]")
        elif v and not seen[0]:
            # another machine's commit may be among them: a discard could revert it everywhere
            console.print(f"   [yellow]{v.title}: origin is out of reach — its changes stay as they are, "
                          "for the next sync[/]")
            logline(f"{n}: origin out of reach at close — left for the next sync")
            rc = 1
            continue
        if v and seen and seen[1] and not commit_or_discard(v, seen[1]):
            drop.append(n)
        else:
            keep.append(n)
    if drop:
        discarded = run("nc-repo-sync", "--discard", *[a for n in drop for a in ("--repo", n)])
        logline(f"discard of {' '.join(drop)}: exit {discarded}")
        rc = discarded or rc
    if keep:
        argv = [*SYNC, "--yes", "--message", f"obsidian: session on {socket.gethostname()}"]
        for n in keep:
            argv += ["--repo", n]
        committed = run(*argv)
        logline(f"commit of {' '.join(keep)}: exit {committed}")
        rc = committed or rc
    elif rc != 0:
        hold()  # no orchestrator window holds the failure on screen
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    RECEIPT.write_text(f"{rc}\n")
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(prog="obsidian-vault", description=(__doc__ or "").split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("entries", help="one launcher entry per vault")
    sub.add_parser("open", help="sync a vault, then open it in the session").add_argument("vault")
    sub.add_parser("launch", help="plain Obsidian and obsidian:// links: into the session, "
                                  "picking no vault").add_argument("uri", nargs="?")
    sub.add_parser("code-cache", help="the session unit's ExecStartPre: drop Obsidian's code cache "
                                      "when BIN is another build").add_argument("bin", metavar="BIN")
    sub.add_parser("close", help="the session unit's ExecStopPost: commit the vaults picked")
    sub.add_parser("commit", help="close's window: the commit of these vaults").add_argument("vaults", nargs="+")
    a = ap.parse_args()
    if a.cmd == "entries":
        return cmd_entries()
    if a.cmd == "open":
        return cmd_open(a.vault)
    if a.cmd == "launch":
        return cmd_launch(a.uri)
    if a.cmd == "code-cache":
        return cmd_code_cache(a.bin)
    if a.cmd == "close":
        return cmd_close()
    return cmd_commit(a.vaults)


if __name__ == "__main__":
    sys.exit(main())
