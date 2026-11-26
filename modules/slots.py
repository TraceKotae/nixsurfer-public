"""slots: a Claude session in every checkout of a repo, one kitty tab each (zaneyos ADR 0018).

A repo's slots are its checkouts side by side in one of the roots: NAME, NAME-2, NAME-3, ...
(SLOTS_ROOTS, set by slots.nix).

    slots NAME            one kitty window, a tab per checkout; run again, it adds the tabs closed since
    slots NAME --status   per checkout: its tab, the session in it, its branch, whether its work is on
                          main, and the conversation the tab would bring back
    slots --run DIR       one checkout's loop, what each tab runs
    slots --hook RECORD   the SessionStart hook of every session a tab starts (below)

NAME is a repo's folder name, ROOT/NAME when two roots hold it (gitlab/forgebee), or a path.

Each tab loops over its checkout:
 1. While another Claude session works there (a process whose working folder is inside it, named by
    `claude agents --json`), it waits. When that session ends, it waits GRACE_S more, so a session
    resumed by hand in that terminal keeps the checkout.
 2. The tab's record, ~/.local/state/slots/<checkout>.json, names the conversation the tab runs and
    whether it is still open (below). An open one that holds a conversation is resumed, straight in:
    `claude --remote-control --effort max --resume ID`, the checkout untouched (zaneyos ADR 0018,
    amendment of 2026-11-22). Anything else goes on to 3.
 3. git fetch origin, then the check: would putting the checkout on main lose anything? Not when the
    tree is clean, no merge or rebase is half done, and HEAD is in origin/main or some commit on main
    since the branch point holds every file the branch changed exactly as the branch has it (a squash
    merge; merge-watch's commit moved onto main). Anything else is not proven, and never touched.
 4. Safe: switch to main, bring it to origin/main, delete the branch it came from (sha in the log),
    start `claude --remote-control --effort max --session-id NEW`, unnamed: it names itself (Remote
    Control: after its last meaningful message, HOSTNAME-word-word until there is one). Not safe: touch
    nothing, start the same session with a first turn that has it look at that work and report, then
    wait for Daniel's keep, merge or discard; a notification says so. The tab bar shows
    `SLOT · <the session's title>`.
 5. When the session ends cleanly (exit 0: /exit typed, Ctrl+C twice), its
    record closes and a fresh session follows after RESPAWN_S (Enter: now, p: pause, q: close the
    slot). Any other end (a crash, a kill) leaves the record open, and the same wait resumes it; a
    resume that ends within QUICK_S closes it, with a notification, and a fresh session follows.
    QUICK_MAX sessions in a row that end within QUICK_S of starting stop the tab, with a notification.
Closing a tab closes its slot, and `slots NAME` brings it back. One loop per checkout: a lock in
$XDG_RUNTIME_DIR/slots. Every step is a line in ~/.local/state/slots/log.

The record outlives the tab. It is written and synced before each session starts, so a power cut
cannot lose it, and only a clean exit seen by the tab closes it. A tab killed under its session (the
tab or window closed, a reboot: SIGHUP or SIGTERM, which end the loop at once) or a power cut leaves it
open, so the tab's next start resumes the conversation. Claude itself exits 0 a second after its
terminal hangs up, as after /exit, so the loop has to be gone by then; it is (measured 2026-11-22). The
session keeps the record current: every session a tab starts runs `slots --hook RECORD` at
SessionStart, given on its command line with --settings so no other session runs it (beside the
user's own SessionStart hooks, measured), which writes the id a /clear or /resume inside the session
moved it to. A session whose hook has not reported HOOK_WAIT_S in is a log line and a notification.

Reads only, until the check says safe: every git call runs with GIT_OPTIONAL_LOCKS=0, so a status read
never takes index.lock in a checkout where a session may be committing.

THE SAME FILE runs on nixsurfer: github.com/TraceKotae/nixsurfer, modules/slots.py (its ADR-0030). It
is this file byte for byte (Daniel, 2026-11-26), so a fix made in either repo goes into the other as
the whole file, and nothing in it is one machine's: each machine's slots.nix sets its roots, and
nixsurfer's opens its credential store before a window opens. Before changing either, check that they
are still the same:
  cmp <zaneyos clone>/modules/home/cli/slots.py <nixsurfer clone>/modules/slots.py
"""
from __future__ import annotations

import fcntl
import getpass
import hashlib
import json
import os
import re
import select
import shlex
import signal
import subprocess
import sys
import termios
import time
import traceback
import tty
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

ACCENT = "#af87ff"  # slots' own accent, beside boot-blue, poweroff-orange, sync-green, mullvad-tan
GRACE_S = int(os.environ.get("SLOTS_GRACE_S", "20"))
RESPAWN_S = int(os.environ.get("SLOTS_RESPAWN_S", "5"))
QUICK_S = int(os.environ.get("SLOTS_QUICK_S", "60"))
QUICK_MAX = 3
HOOK_WAIT_S = int(os.environ.get("SLOTS_HOOK_WAIT_S", "60"))
FETCH_TIMEOUT_S = 90
MAIN_SCAN = 1000    # main commits searched for the branch's files; past that, not proven

ROOTS = [Path(p) for p in os.environ.get("SLOTS_ROOTS", "").split(":") if p]  # each machine's slots.nix sets them
RUN = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/slots-{os.getuid()}") / "slots"
STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "slots"
LOG = STATE / "log"
CLAUDE_HOME = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")  # Claude's own variable
CLAUDE_COMMS = {".claude-wrapped", "claude"}
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# The slots window's tab titles: kitty's default template, with the slot in front — the last part of
# the folder its tab's first process (the loop, started in the checkout) works in. The sessions are
# unnamed and title themselves, so the tab is where the slot shows. kitty reads it as an f-string.
TAB_TITLE = ("{fmt.fg.red}{bell_symbol}{activity_symbol}{secure_input_symbol}{fmt.fg.tab}"
             "{tab.last_focused_progress_percent}{tab.active_oldest_wd.rsplit('/', 1)[-1]} · {title}")

# claude, kitty and hyprctl come from the session's PATH on purpose (slots.nix): a fresh session runs
# the claude the system has now, and `kitty @` and hyprctl talk to the kitty and Hyprland that run.
for _d in ("/run/current-system/sw/bin", f"/etc/profiles/per-user/{getpass.getuser()}/bin"):
    if _d not in os.environ.get("PATH", "").split(":"):
        os.environ["PATH"] = os.environ.get("PATH", "") + ":" + _d
GIT_ENV = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}

log_error = ""  # set when the log cannot be written; every screen shows it


class Refusal(Exception):
    pass


# ---------------------------------------------------------------------------------------------
# Small readers


def git(slot: Path, *args: str, timeout: float = 30) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-C", str(slot), *args], capture_output=True, text=True,
                              env=GIT_ENV, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"git {args[0]} gave no answer in {timeout:.0f} s")
    except OSError as e:
        return subprocess.CompletedProcess(args, 127, "", f"git could not run: {e}")


def out(slot: Path, *args: str) -> str:
    return git(slot, *args).stdout.strip()


def why(r: subprocess.CompletedProcess) -> str:
    """git's own words for a failure: its first fatal/error line, else its last line."""
    lines = [s.strip() for s in (r.stderr or r.stdout or "").splitlines() if s.strip()]
    for s in lines:
        if s.startswith(("fatal:", "error:")):
            return s
    return lines[-1] if lines else f"exit {r.returncode}"


def git_path(slot: Path, name: str) -> Path:
    p = Path(out(slot, "rev-parse", "--git-path", name))
    return p if p.is_absolute() else slot / p


def log(who: str, msg: str) -> None:
    global log_error
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {who}  {msg}\n")
        log_error = ""
    except OSError as e:
        log_error = f"the log {LOG} cannot be written: {e.strerror}"


def notify(summary: str, body: str, urgency: str = "normal") -> None:
    try:
        r = subprocess.run(["notify-send", "-a", "slots", "-u", urgency, summary, body],
                           capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            log("slots", f"notify-send failed ({why(r)}): {summary}")
    except (OSError, subprocess.TimeoutExpired) as e:
        log("slots", f"notify-send failed ({e}): {summary}")


def dur(s: float) -> str:
    s = int(max(0, s))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60:02d}s"
    return f"{s // 3600}h {s % 3600 // 60:02d}m"


def clock(ts: float | None) -> str:
    if ts is None:
        return "never"
    t, today = time.localtime(ts), time.localtime()
    return time.strftime("%H:%M" if t[:3] == today[:3] else "%d %b %H:%M", t)


def exit_text(rc: int | str) -> str:
    if isinstance(rc, str):
        return rc
    return f"killed by signal {-rc}" if rc < 0 else f"exit {rc}"


# ---------------------------------------------------------------------------------------------
# A checkout, and whether its work is on main


@dataclass
class Checkout:
    branch: str = ""
    head: str = ""
    upstream: str = "origin/main"
    main: str = "main"
    om: str = ""
    fetched: float | None = None
    dirty: list[str] = field(default_factory=list)
    ops: list[str] = field(default_factory=list)
    ahead: int = 0
    behind: int = 0
    files: list[str] = field(default_factory=list)
    commits: list[str] = field(default_factory=list)
    landed_at: str = ""
    landed_subject: str = ""
    error: str = ""

    @property
    def verdict(self) -> str:
        """none | landed | unproven | dirty | op | error"""
        if self.error:
            return "error"
        if self.ops:
            return "op"
        if self.dirty:
            return "dirty"
        if self.ahead == 0:
            return "none"
        if self.landed_at or not self.files:
            return "landed"
        return "unproven"

    @property
    def safe(self) -> bool:
        return self.verdict in ("none", "landed")

    @property
    def on_main(self) -> bool:
        return self.branch == self.main


def read_checkout(slot: Path) -> Checkout:
    c = Checkout()
    if not slot.is_dir():
        c.error = f"{slot} does not exist"
        return c
    r = git(slot, "rev-parse", "HEAD")
    if r.returncode != 0:
        c.error = why(r)
        return c
    c.head = r.stdout.strip()
    c.branch = out(slot, "branch", "--show-current")
    up = out(slot, "symbolic-ref", "--short", "refs/remotes/origin/HEAD") or "origin/main"
    c.upstream, c.main = up, up.split("/", 1)[-1]
    c.om = out(slot, "rev-parse", "--verify", "--quiet", up)
    if not c.om:
        c.error = f"there is no {up} in this checkout"
        return c
    fh = git_path(slot, "FETCH_HEAD")
    c.fetched = fh.stat().st_mtime if fh.exists() else None
    st = git(slot, "status", "--porcelain")
    if st.returncode != 0:
        c.error = why(st)
        return c
    c.dirty = st.stdout.splitlines()
    for name, what in (("MERGE_HEAD", "a merge"), ("rebase-merge", "a rebase"), ("rebase-apply", "a rebase"),
                       ("CHERRY_PICK_HEAD", "a cherry-pick"), ("REVERT_HEAD", "a revert"),
                       ("BISECT_LOG", "a bisect")):
        if git_path(slot, name).exists() and what not in c.ops:
            c.ops.append(what)
    c.ahead = int(out(slot, "rev-list", "--count", f"{up}..HEAD") or 0)
    c.behind = int(out(slot, "rev-list", "--count", f"HEAD..{up}") or 0)
    if c.ahead:
        base = out(slot, "merge-base", "HEAD", up)
        c.files = out(slot, "diff", "--no-renames", "--name-only", base, "HEAD").splitlines()
        c.commits = out(slot, "log", "--format=%h %s", f"{base}..HEAD", "-n", "5").splitlines()
        if c.files:
            mains = out(slot, "rev-list", "--first-parent", f"--max-count={MAIN_SCAN}", f"{base}..{up}").split()
            for m in mains:
                if git(slot, "diff", "--quiet", m, "HEAD", "--", *c.files).returncode == 0:
                    c.landed_at = m
                    c.landed_subject = out(slot, "log", "-1", "--format=%s", m)
                    break
    return c


def problems_of(c: Checkout) -> list[str]:
    """What keeps a checkout from main, in words its session can act on."""
    v = c.verdict
    if v == "unproven":
        where = f"branch {c.branch}" if c.branch else "a detached HEAD"
        files = ", ".join(c.files[:12]) + (f" and {len(c.files) - 12} more" if len(c.files) > 12 else "")
        commits = "; ".join(c.commits) + (" …" if c.ahead > len(c.commits) else "")
        return [f"{where} at {c.head[:8]} has {c.ahead} commit(s) not in {c.upstream} ({commits}), and no "
                f"commit on {c.upstream} holds the {len(c.files)} file(s) they changed as they have them: {files}"]
    if v == "dirty":
        shown = ", ".join(s.strip() for s in c.dirty[:12]) + (" …" if len(c.dirty) > 12 else "")
        return [f"{len(c.dirty)} uncommitted change(s) (git status --porcelain): {shown}"]
    if v == "op":
        return [f"git is in the middle of {' and '.join(c.ops)}"]
    if v == "error":
        return [f"git could not read the checkout: {c.error}"]
    return []


# ---------------------------------------------------------------------------------------------
# Who else is in a checkout


def claude_pids(slot: Path) -> list[int]:
    """Claude processes whose working folder is this checkout or inside it."""
    s = str(slot)
    found = []
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            if (p / "comm").read_text().strip() not in CLAUDE_COMMS:
                continue
            cwd = os.readlink(p / "cwd")
        except OSError:
            continue
        if cwd == s or cwd.startswith(s + "/"):
            found.append(int(p.name))
    return sorted(found)


def parent(pid: int) -> int:
    return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])


def agents() -> list | None:
    try:
        r = subprocess.run(["claude", "agents", "--json"], capture_output=True, text=True, timeout=15)
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None


def hypr_clients() -> list:
    """Hyprland's windows, to say which one a session runs in. hyprctl answers only inside a Hyprland
    session, so anywhere else (nixsurfer's Plasma, an ssh login) there is nothing to ask: []."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return []
    try:
        return json.loads(subprocess.run(["hyprctl", "clients", "-j"], capture_output=True, text=True,
                                         timeout=5).stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return []


UNSET: list = []


def session_info(pid: int, listed: list | None = UNSET, clients: list | None = None) -> dict:
    """What a Claude process is: its name and status (claude agents --json; None = could not be read)
    and, under Hyprland, the window it runs in."""
    info: dict = {"pid": pid}
    listed = agents() if listed is UNSET else listed
    if listed is None:
        info["unread"] = True
    else:
        info.update(next((a for a in listed if a.get("pid") == pid), {"unlisted": True}))
    by_pid = {c.get("pid"): c for c in (hypr_clients() if clients is None else clients)}
    q = pid
    try:
        for _ in range(16):
            if q in by_pid:
                c = by_pid[q]
                info["where"] = f"{c.get('class', '?')} on workspace {c['workspace']['name']}"
                break
            q = parent(q)
            if q <= 1:
                break
    except (OSError, IndexError, ValueError, KeyError):
        pass
    return info


def describe(info: dict) -> str:
    name = info.get("name") or ("not in claude agents" if info.get("unlisted") else "name unread")
    if info.get("unread"):
        name = "name unread (claude agents --json failed)"
    parts = [name, f"pid {info['pid']}"]
    if info.get("status"):
        parts.append(info["status"])
    if info.get("where"):
        parts.append(info["where"])
    return ", ".join(parts)


# ---------------------------------------------------------------------------------------------
# One loop per checkout: the lock


def slot_id(path: Path) -> str:
    return str(path).strip("/").replace("/", "-")


def socket_of(root: Path, name: str) -> str:
    """The slots window's remote-control socket, abstract and short: Linux caps the name at 107 bytes."""
    return f"unix:@slots-{name[:40]}-{hashlib.sha1(str(root / name).encode()).hexdigest()[:10]}"


def lock_path(slot: Path) -> Path:
    return RUN / f"{slot_id(slot)}.lock"


def take_lock(slot: Path) -> int | None:
    """The slot's lock, held for the loop's life (the kernel frees it however the loop ends)."""
    RUN.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path(slot), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    return fd


def tab_pid(slot: Path) -> int | None:
    """The pid of the loop that holds this slot, or None when no tab runs it."""
    p = lock_path(slot)
    try:
        fd = os.open(p, os.O_RDONLY)
    except FileNotFoundError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            txt = p.read_text().strip()
            return int(txt) if txt.isdigit() else -1
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


# ---------------------------------------------------------------------------------------------
# The conversation a tab runs: its record, which outlives the tab, a reboot and a power cut


def record_path(slot: Path) -> Path:
    return STATE / f"{slot_id(slot)}.json"


def load_record(path: Path, who: str) -> dict | None:
    """A record, None when there is none; one that cannot be read is said in the log, and is none."""
    try:
        rec = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        log(who, f"the record {path} cannot be read ({e}); taken as none")
        return None
    if not isinstance(rec, dict) or not UUID_RE.fullmatch(str(rec.get("session", ""))):
        log(who, f"the record {path} names no session id; taken as none")
        return None
    return rec


def save_record(path: Path, rec: dict, who: str) -> bool:
    """Whole or not at all, and on the disk when this returns: a power cut leaves the old record or
    the new one. One that cannot be written is a log line and a notification."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tmp.open("w") as f:
            json.dump(rec, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        d = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
        return True
    except OSError as e:
        log(who, f"the record {path} cannot be written: {e}")
        notify(f"{who}: no record", f"{path} cannot be written ({e.strerror}): this conversation does "
               "not come back if its tab dies.", "critical")
        return False


def read_record(slot: Path) -> dict | None:
    return load_record(record_path(slot), slot.name)


def write_record(slot: Path, rec: dict) -> bool:
    return save_record(record_path(slot), {**rec, "checkout": str(slot)}, slot.name)


@dataclass
class Conversation:
    session: str
    transcript: Path
    title: str
    at: float  # when the transcript was last written


def prompt_text(d: dict) -> str:
    m = d.get("message")
    c = m.get("content") if isinstance(m, dict) else None
    if isinstance(c, list):
        c = next((b.get("text") for b in c if isinstance(b, dict) and b.get("type") == "text"), "")
    return " ".join(str(c or "").split())


def read_transcript(t: Path) -> tuple[bool, str]:
    """Whether a transcript holds a message of the user's or Claude's, and its title: Claude's
    ai-title, else the first prompt. A line a power cut tore is skipped."""
    held, title, first = False, "", ""
    with t.open(errors="replace") as f:
        for line in f:
            if '"ai-title"' not in line and (held or ('"user"' not in line and '"assistant"' not in line)):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            kind = d.get("type") if isinstance(d, dict) else None
            if kind == "ai-title" and d.get("aiTitle"):
                title = " ".join(str(d["aiTitle"]).split())
            elif kind in ("user", "assistant"):
                held = True
                first = first or (prompt_text(d) if kind == "user" else "")
    return held, title or first


def conversation_of(session: str) -> tuple[Conversation | None, str]:
    """A session's conversation, or None and why: its transcript is not there, cannot be read, or holds
    no message (a session nobody wrote to). Claude keeps a session as projects/<folder>/<id>.jsonl;
    looked up by id, so how it names the folder stays Claude's business, and of two files under one id
    the newest that holds a conversation counts."""
    found = list(CLAUDE_HOME.glob(f"projects/*/{session}.jsonl")) if UUID_RE.fullmatch(session) else []
    if not found:
        return None, f"its transcript is not in {CLAUDE_HOME}/projects"
    unread = []
    for t in sorted(found, key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True):
        try:
            at = t.stat().st_mtime
            held, title = read_transcript(t)
        except OSError as e:
            unread.append(f"{t} cannot be read: {e.strerror}")
            continue
        if held:
            return Conversation(session, t, (title or session)[:72], at), ""
    return None, "; ".join(unread) if unread else "nobody wrote to it"


def hook_settings(slot: Path) -> str:
    """The settings each session a tab starts gets on its command line: one SessionStart hook, so a
    /clear or /resume inside the session moves the tab's record with it. Claude adds it to the user's
    own SessionStart hooks (measured: /hooks lists both)."""
    hook = " ".join(shlex.quote(a) for a in [*self_cmd(), "--hook", str(record_path(slot))])
    return json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": hook}]}]}})


def run_hook(record: Path) -> int:
    """SessionStart, inside a session a tab started: the id Claude hands the hook goes into the tab's
    record. Prints nothing, since what a SessionStart hook prints goes into the session's context, and
    exits 0 always; a failure is a log line, and the tab notices the missing report (HOOK_WAIT_S)."""
    who = "slots"
    try:
        data = json.load(sys.stdin)
        rec = load_record(record, who) or {}
        who = Path(str(rec.get("checkout") or data.get("cwd") or "slots")).name
        sid, source = str(data.get("session_id", "")), str(data.get("source", "?"))
        if not UUID_RE.fullmatch(sid):
            raise ValueError(f"no session id in what Claude sent (keys: {', '.join(sorted(data))})")
        old = rec.get("session")
        rec.update(session=sid, open=True, reported=time.time(), source=source)
        if save_record(record, rec, who) and old != sid:
            log(who, f"the session is now {sid} ({source}; it was {old})")
    except Exception as e:  # a hook must never fail the session; the tab hears of it through the log
        log(who, f"the session-start hook could not write {record}: {e!r}")
    return 0


# ---------------------------------------------------------------------------------------------
# A repo and its slots


def number(path: Path, name: str) -> int:
    return 1 if path.name == name else int(path.name.rsplit("-", 1)[1])


def slots_of(root: Path, name: str) -> list[Path]:
    pat = re.compile(re.escape(name) + r"(-\d+)?")
    try:
        found = [d for d in root.iterdir() if pat.fullmatch(d.name) and (d / ".git").exists()]
    except OSError:
        return []
    return sorted(found, key=lambda d: number(d, name))


def find_repo(arg: str) -> tuple[Path, str]:
    if arg.startswith(("/", "~", ".")):
        d = Path(arg).expanduser().resolve()
        if not slots_of(d.parent, d.name):
            raise Refusal(f"{d} is not a git checkout")
        return d.parent, d.name
    if not ROOTS:
        raise Refusal("SLOTS_ROOTS names no root (each machine's slots.nix sets it): give the checkout's path")
    if "/" in arg:
        rootname, name = arg.split("/", 1)
        roots = [r for r in ROOTS if r.name == rootname]
        if not roots or not name or "/" in name:
            raise Refusal(f"{arg}: ROOT/NAME takes one of {', '.join(r.name for r in ROOTS)} and a folder name")
        if not slots_of(roots[0], name):
            raise Refusal(f"no checkout named {name} or {name}-N in {roots[0]}")
        return roots[0], name
    found = [r for r in ROOTS if slots_of(r, arg)]
    if not found:
        raise Refusal(f"no checkout named {arg} or {arg}-N in {', '.join(str(r) for r in ROOTS)}")
    if len(found) > 1:
        raise Refusal(f"{arg} is in {' and in '.join(str(r) for r in found)}: say which, "
                      + " or ".join(f"{r.name}/{arg}" for r in found))
    return found[0], arg


# ---------------------------------------------------------------------------------------------
# Drawing


BADGE = {"ready": "bold black on green", "waiting": "bold black on #5fafff", "grace": "bold black on #87d7ff",
         "held": "bold black on yellow", "error": "bold white on red", "accent": f"bold black on {ACCENT}"}


def header(title: str, kind: str, label: str) -> Panel:
    return Panel(Group(Align.center(Text(title, style=f"bold {ACCENT}")),
                       Align.center(Text(f" {label} ", style=BADGE[kind]))),
                 box=box.HEAVY, border_style=ACCENT, padding=(1, 2))


def box_panel(body, title: str, border: str) -> Panel:
    return Panel(body, title=f"[bold]{title}[/]", title_align="left", border_style=border, padding=(0, 1))


def kv() -> Table:
    t = Table.grid(padding=(0, 2))
    t.add_column(style="dim", no_wrap=True)
    t.add_column()
    return t


def verdict_text(c: Checkout) -> Text:
    v = c.verdict
    if v == "none":
        behind = f", {c.behind} behind" if c.behind else ""
        return Text(f"✓ nothing of its own: HEAD is in {c.upstream}{behind}", style="green")
    if v == "landed":
        if not c.files:
            return Text("✓ its commits change no file", style="green")
        return Text(f"✓ on main by content: {c.landed_at[:8]} holds its {len(c.files)} file(s) exactly "
                    f"· {c.landed_subject[:72]}", style="green")
    if v == "unproven":
        return Text(f"↑ not proven: {c.ahead} commit(s), {len(c.files)} file(s) that no commit on main holds "
                    "as the branch has them", style="yellow")
    if v == "dirty":
        return Text(f"↑ {len(c.dirty)} uncommitted change(s)", style="yellow")
    if v == "op":
        return Text(f"↑ in the middle of {' and '.join(c.ops)}", style="yellow")
    return Text(f"✗ {c.error}", style="red")


def checkout_panel(slot: Path, c: Checkout) -> Panel:
    t = kv()
    t.add_row("folder", str(slot))
    if c.error:
        t.add_row("git", Text(f"✗ {c.error}", style="red"))
        return box_panel(t, "checkout", "red")
    t.add_row("branch", f"{c.branch or '(detached HEAD)'} @ {c.head[:8]}")
    fetched = f"fetched {clock(c.fetched)}, {dur(time.time() - c.fetched)} ago" if c.fetched else "never fetched"
    t.add_row("main", f"{c.upstream} @ {c.om[:8]} · {fetched}")
    t.add_row("verdict", verdict_text(c))
    return box_panel(t, "checkout", "#5fafff")


def footer(keys: str) -> Group:
    parts = [Text(keys, style="dim")]
    if log_error:
        parts.append(Text(f"✗ {log_error}", style="red"))
    return Group(*parts)


# ---------------------------------------------------------------------------------------------
# A tab


class Tab:
    def __init__(self, slot: Path):
        self.slot = slot
        self.name = slot.name
        self.console = Console()
        self.shown_title = ""
        self.seen: set[str] = set()  # session ids of the other sessions wait_free waited for

    def title(self, glyph: str, state: str) -> None:
        t = f"{glyph} {state}"  # the window's tab template puts the slot in front (TAB_TITLE)
        if t != self.shown_title:
            os.write(1, f"\x1b]2;{t}\x07".encode())
            self.shown_title = t

    def screen(self, draw, step, keys: dict[str, str]) -> str:
        """Show draw() until step() returns an outcome or a key in `keys` does; redrawn every second."""
        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        termios.tcflush(fd, termios.TCIFLUSH)  # keys typed before the screen opened (into a session) mean nothing here
        try:
            tty.setcbreak(fd)
            with Live(console=self.console, screen=True, auto_refresh=False, redirect_stdout=False) as live:
                while True:
                    outcome = step()
                    if outcome:
                        return outcome
                    live.update(draw(), refresh=True)
                    if select.select([fd], [], [], 1.0)[0]:
                        for k in os.read(fd, 64).decode(errors="ignore"):
                            if k in keys:
                                return keys[k]
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)

    @contextmanager
    def progress(self):
        """A screen of steps, each a line; yields say(glyph, text, style) and redo(glyph, text, style)."""
        lines: list[tuple[str, str, str]] = []
        self.title("…", "preparing")
        with Live(console=self.console, screen=True, auto_refresh=False, redirect_stdout=False) as live:
            def draw():
                body = Text()
                for glyph, text, style in lines:
                    body.append(f"{glyph} ", style=style or "bold")
                    body.append(f"{text}\n", style=style)
                live.update(Group(header(f"slots · {self.name}", "accent", "… preparing"),
                                  box_panel(body, str(self.slot), ACCENT), footer("")), refresh=True)

            def say(glyph: str, text: str, style: str = "") -> None:
                lines.append((glyph, text, style))
                draw()

            def redo(glyph: str, text: str, style: str = "") -> None:
                lines[-1] = (glyph, text, style)
                draw()

            draw()
            yield say, redo

    def wait_free(self) -> str:
        """Returns "free" once no other Claude session is in the checkout (and the grace is over), or "quit"."""
        if not claude_pids(self.slot):
            return "free"
        st: dict = {"info": None, "at": 0.0, "grace": None, "logged": None, "c": None, "c_at": 0.0}

        def step():
            now = time.monotonic()
            pids = claude_pids(self.slot)
            if pids:
                st["grace"] = None
                if st["info"] is None or st["info"]["pid"] != pids[0] or now - st["at"] > 5:
                    listed = agents()
                    st["info"], st["at"] = session_info(pids[0], listed), now
                    self.seen.update(a["sessionId"] for a in listed or []
                                     if a.get("pid") in pids and isinstance(a.get("sessionId"), str))
                if st["logged"] != pids[0]:
                    log(self.name, f"waiting: another Claude session is here ({describe(st['info'])})")
                    st["logged"] = pids[0]
                if st["c"] is None or now - st["c_at"] > 15:
                    st["c"], st["c_at"] = read_checkout(self.slot), now
                return None
            if st["grace"] is None:
                st["grace"] = now + GRACE_S
                log(self.name, f"the other session ended; taking over in {GRACE_S} s")
            return "free" if now >= st["grace"] else None

        def draw():
            if st["grace"] is not None:
                left = int(st["grace"] - time.monotonic()) + 1
                self.title("◷", f"taking over in {left}s")
                body = Text(f"It ended. A session started here in the next {left} s (one you resume by hand in "
                            "its terminal) keeps the checkout; otherwise this tab takes over.")
                return Group(header(f"slots · {self.name}", "grace", f"◷ taking over in {left} s"),
                             box_panel(body, "the other session", "#87d7ff"), footer("q: close this slot"))
            info = st["info"] or {"pid": "?"}
            self.title("◷", "waiting")
            t = kv()
            t.add_row("session", describe(info))
            if info.get("startedAt"):
                t.add_row("up", dur(time.time() - info["startedAt"] / 1000))
            t.add_row("then", f"when it ends: {GRACE_S} s more, then fetch, check, and a fresh session here")
            parts = [header(f"slots · {self.name}", "waiting", f"◷ waiting · {info.get('name') or 'a session'} is here"),
                     box_panel(t, "another Claude session works in this checkout", "#5fafff")]
            if st["c"] is not None:
                parts.append(checkout_panel(self.slot, st["c"]))
            parts.append(footer("q: close this slot"))
            return Group(*parts)

        return self.screen(draw, step, {"q": "quit", "Q": "quit"})

    def between(self, last: tuple, conv: Conversation | None) -> str:
        """After a session of this tab ends: "go" after RESPAWN_S (or Enter), "quit" on q; p pauses.
        What follows is a fresh session, or the same conversation (conv) when it did not end cleanly."""
        rc, secs, at = last
        ended = Text(f"{exit_text(rc)} after {dur(secs)}, at {clock(at)}.")
        if conv is not None:
            ended.append(f"\nNot a clean exit, so its conversation comes back: «{conv.title}» ({conv.session}).")
        what = "resuming it" if conv is not None else "a fresh session"
        until = time.monotonic() + RESPAWN_S

        def draw_count():
            left = max(0, int(until - time.monotonic()) + 1)
            self.title("↻", f"{'resuming' if conv is not None else 'fresh session'} in {left}s")
            return Group(header(f"slots · {self.name}", "accent", f"↻ {what} in {left} s"),
                         box_panel(ended, "the session ended", ACCENT),
                         footer("Enter: now · p: pause · q: close this slot"))

        def draw_paused():
            self.title("⏸", "paused")
            return Group(header(f"slots · {self.name}", "held", "⏸ paused"),
                         box_panel(ended, "the session ended", ACCENT),
                         footer(f"Enter: {what} · q: close this slot"))

        outcome = self.screen(draw_count, lambda: "go" if time.monotonic() >= until else None,
                              {"\n": "go", "\r": "go", "p": "pause", "P": "pause", "q": "quit", "Q": "quit"})
        if outcome == "pause":
            log(self.name, "paused")
            outcome = self.screen(draw_paused, lambda: None, {"\n": "go", "\r": "go", "q": "quit", "Q": "quit"})
        return outcome

    def stopped(self, last: tuple) -> str:
        rc, secs, at = last
        body = Text(f"{QUICK_MAX} sessions in a row ended within {QUICK_S} s of starting; the last: "
                    f"{exit_text(rc)} after {dur(secs)}, at {clock(at)}. An expired login or a broken update "
                    "does this: `claude` started by hand in this folder shows why.")

        def draw():
            self.title("✗", "stopped")
            return Group(header(f"slots · {self.name}", "error", "✗ stopped"),
                         box_panel(body, "no more fresh sessions until you say", "red"),
                         footer("r: try again · q: close this slot"))

        return self.screen(draw, lambda: None, {"r": "retry", "R": "retry", "q": "quit", "Q": "quit"})

    def notice(self, kind: str, label: str, body: str, wait_s: float = 30) -> None:
        """A last screen before the tab closes: until a key, or wait_s."""
        until = time.monotonic() + wait_s

        def draw():
            self.title("✗" if kind == "error" else "·", label)
            return Group(header(f"slots · {self.name}", kind, label), box_panel(Text(body), str(self.slot), ACCENT),
                         footer("Enter or q closes this tab"))

        self.screen(draw, lambda: "done" if time.monotonic() >= until else None,
                    {k: "done" for k in "\n\r q"})


# ---------------------------------------------------------------------------------------------
# Taking over a checkout, and the session


CLAUDE_BASE = ["claude", "--remote-control", "--effort", "max"]


def claude_cmd(slot: Path, *, session: str = "", resume: str = "", first_turn: str | None = None) -> list[str]:
    """Unnamed, so the session names itself (Daniel). `--remote-control` takes an optional name: the
    option right after it keeps a first turn from being taken for one. A fresh session gets its id from
    the tab (--session-id), so the record names it before it starts; a resumed one keeps its id and its
    Remote Control link (measured). Both get the hook that keeps the record current."""
    which = ["--resume", resume] if resume else ["--session-id", session]
    cmd = [*CLAUDE_BASE, *which, "--settings", hook_settings(slot)]
    return cmd + [first_turn] if first_turn else cmd


def prepare(tab: Tab) -> tuple[Checkout, list[str], str]:
    """Fetch, check, and put a safe checkout on main at origin/main.

    Returns (checkout, problems, fetch note). No problems: the checkout is on main, at origin/main as
    just fetched (or as last fetched, which the note says).
    """
    slot, name = tab.slot, tab.name
    with tab.progress() as (say, redo):
        say("…", "git fetch origin")
        t0 = time.monotonic()
        f = git(slot, "fetch", "origin", timeout=FETCH_TIMEOUT_S)
        if f.returncode == 0:
            redo("✓", f"fetched origin ({time.monotonic() - t0:.1f} s)", "green")
            note = f"origin was fetched just now ({clock(time.time())})"
        else:
            c0 = read_checkout(slot)
            note = (f"the fetch failed ({why(f)}), so origin/main is as of the last fetch, "
                    f"{clock(c0.fetched)}")
            redo("✗", note, "yellow")
            log(name, f"fetch failed: {why(f)}")
        c = read_checkout(slot)
        problems = problems_of(c)
        if problems:
            say("↑", f"not putting it on main: {verdict_text(c).plain[2:]}", "yellow")
            return c, problems, note
        say("✓", verdict_text(c).plain[2:], "green")
        left, left_head, left_verdict = (c.branch, c.head, c.verdict) if not c.on_main else ("", "", "")
        if not c.on_main:
            r = git(slot, "switch", c.main)
            if r.returncode != 0:
                say("✗", f"git switch {c.main}: {why(r)}", "red")
                return c, [f"`git switch {c.main}` failed: {why(r)}"] + problems_of(c), note
            say("✓", f"switched to {c.main}, off {left or 'a detached HEAD'}", "green")
            log(name, f"switched to {c.main}, off {left or 'a detached HEAD'} at {left_head[:8]}")
            c = read_checkout(slot)
            problems = problems_of(c)
            if problems:  # main itself holds commits that are not on origin/main
                say("↑", f"{c.main} itself: {verdict_text(c).plain[2:]}", "yellow")
                return c, problems, note
        if c.ahead:  # main's own commits, on origin/main by content: main goes to origin/main
            old = c.head
            r = git(slot, "reset", "--keep", c.upstream)
            if r.returncode != 0:
                say("✗", f"git reset --keep {c.upstream}: {why(r)}", "red")
                return c, [f"`git reset --keep {c.upstream}` failed: {why(r)}"], note
            say("✓", f"{c.main} moved to {c.upstream} ({c.om[:8]}); its own commits were on main by content", "green")
            log(name, f"{c.main} reset to {c.upstream} {c.om[:8]} (was {old[:8]}, its commits on main by content)")
        elif c.behind:
            r = git(slot, "merge", "--ff-only", c.upstream)
            if r.returncode != 0:
                say("✗", f"git merge --ff-only {c.upstream}: {why(r)}", "red")
                return c, [f"`git merge --ff-only {c.upstream}` failed: {why(r)}"], note
            say("✓", f"{c.main} fast-forwarded {c.behind} commit(s) to {c.om[:8]}", "green")
            log(name, f"{c.main} fast-forwarded {c.behind} commit(s) to {c.om[:8]}")
        if left:
            r = git(slot, "branch", "-D", left)
            if r.returncode == 0:
                how = "on main by content" if left_verdict == "landed" else "its commit is on main"
                say("✓", f"deleted {left} (was {left_head[:8]}, {how})", "green")
                log(name, f"deleted branch {left} (was {left_head}; {how})")
            else:  # the checkout is on main already; a branch that stays is no reason to hold
                say("✗", f"git branch -D {left}: {why(r)}", "yellow")
                log(name, f"could not delete branch {left}: {why(r)}")
        c = read_checkout(slot)
        say("▶", " ".join(CLAUDE_BASE), "bold")
        return c, problems_of(c), note


def first_turn(tab: Tab, c: Checkout, problems: list[str], note: str) -> str:
    lines = [f"slots started this session in the checkout {tab.name} ({tab.slot}) and did not put it on main, "
             "because it holds work that is not shown to be on main:"]
    lines += [f"- {p}" for p in problems]
    lines.append(note[0].upper() + note[1:] + ".")
    lines.append("Look at that work: what it is, whether the same change already reached main in another "
                 "form (a merged merge request of this branch, say), and what keeping it, merging it or "
                 "discarding it would take. Report that to Daniel, then wait: change nothing in this "
                 "checkout until he says keep, merge or discard.")
    return "\n".join(lines)


def run_claude(slot: Path, cmd: list[str]) -> tuple[int | str, float]:
    """The session, run the way a shell runs a foreground job: a process group of its own, handed the
    terminal, and handed it back at once after Ctrl+Z, as `fg` would; there is no shell to drop to.

    The group of its own is what lets Claude suspend at all. The tab's loop is its terminal's session
    leader, so the loop's group is orphaned, and the kernel drops a stop signal sent into an orphaned
    group: in that group Claude's Ctrl+Z (which leaves raw mode, then sends itself SIGTSTP) never
    stops it, and it waits in cooked mode for a SIGCONT that never comes (fired 2026-11-15)."""
    fd = sys.stdin.fileno()
    started = time.monotonic()
    termios.tcflush(fd, termios.TCIFLUSH)  # keys typed on the screens before stay there
    prev_ttou = signal.signal(signal.SIGTTOU, signal.SIG_IGN)  # the loop hands the terminal over, and takes it back from the background

    def child() -> None:
        os.setpgid(0, 0)
        os.tcsetpgrp(fd, os.getpgrp())          # allowed from the background: SIGTTOU is ignored, inherited
        signal.signal(signal.SIGTTOU, signal.SIG_DFL)  # an ignored signal would stay ignored across exec

    try:
        try:
            proc = subprocess.Popen(cmd, cwd=slot, preexec_fn=child)
        except (OSError, subprocess.SubprocessError) as e:
            return f"could not start: {e}", time.monotonic() - started
        for call in (lambda: os.setpgid(proc.pid, proc.pid), lambda: os.tcsetpgrp(fd, proc.pid)):
            try:  # the parent does it too, as shells do, so neither side races the other
                call()
            except OSError:
                pass
        while True:
            _, status = os.waitpid(proc.pid, os.WUNTRACED)
            if os.WIFSTOPPED(status):
                os.tcsetpgrp(fd, proc.pid)
                os.killpg(proc.pid, signal.SIGCONT)
                continue
            proc.returncode = os.waitstatus_to_exitcode(status)
            return proc.returncode, time.monotonic() - started
    finally:
        try:
            os.tcsetpgrp(fd, os.getpgrp())  # the terminal comes back to the tab
        except OSError:
            pass
        signal.signal(signal.SIGTTOU, prev_ttou)


def check_hook(tab: Tab, since: float) -> None:
    """HOOK_WAIT_S into a session (SIGALRM): has its SessionStart hook reported since it started? If
    not, a /clear or /resume inside it does not move the record, so after a reboot the tab would bring
    back the conversation the record still names."""
    rec = read_record(tab.slot)
    if rec is not None and (rec.get("reported") or 0) >= since:
        return
    log(tab.name, f"the session-start hook has not reported {HOOK_WAIT_S} s into the session: the record "
        f"still names {rec['session'] if rec else 'nothing'}, and a /clear or /resume inside it is not followed")
    notify(f"{tab.name}: session not followed", f"Its session-start hook (slots --hook) has not reported "
           f"{HOOK_WAIT_S} s in. {LOG} says more.")


def run_slot(slot: Path) -> int:
    tab = Tab(slot)
    if not slot.is_dir():
        tab.notice("error", "✗ no such checkout", f"{slot} does not exist.")
        return 1
    lock = take_lock(slot)
    if lock is None:
        tab.notice("waiting", "· already open", f"This checkout already has its tab (pid {tab_pid(slot)}).", 10)
        return 0

    def hangup(signum, _) -> None:
        """The tab was closed (SIGHUP) or the system goes down (SIGTERM): log it and go, at once (the
        kernel frees the lock). Its session's record stays open: Claude exits 0 a second after its
        terminal hangs up, as after /exit, and this loop must not be there to read that as clean."""
        log(tab.name, "tab closed" if signum == signal.SIGHUP else f"tab ended by {signal.Signals(signum).name}")
        os._exit(128 + signum)

    signal.signal(signal.SIGHUP, hangup)
    signal.signal(signal.SIGTERM, hangup)
    log(tab.name, f"tab opened (pid {os.getpid()})")
    last: tuple | None = None
    quick = 0
    try:
        while True:
            if not slot.is_dir():
                log(tab.name, f"{slot} is gone; tab closes")
                tab.notice("error", "✗ the checkout is gone", f"{slot} no longer exists. This tab closes.")
                return 1
            tab.seen.clear()
            if tab.wait_free() == "quit":
                return 0
            rec = read_record(slot)
            if rec is not None and rec.get("open") and rec["session"] in tab.seen:
                rec.update(open=False, ended=time.time(), how="ran in another terminal and ended there")
                write_record(slot, rec)
                log(tab.name, f"{rec['session']} ran outside this tab and ended there: closed, not resumed")
            conv, why_not = conversation_of(rec["session"]) if rec is not None and rec.get("open") else (None, "")
            if why_not:
                log(tab.name, f"not resumed: {rec['session']}, {why_not}; a fresh session")
                if why_not != "nobody wrote to it":  # the empty session is the everyday case; the rest is news
                    notify(f"{tab.name}: nothing to resume", f"{rec['session']}: {why_not}. A fresh session instead.")
            if last is not None and tab.between(last, conv) == "quit":
                return 0
            since = time.time()
            if conv is not None:
                write_record(slot, {"session": conv.session, "open": True, "since": since, "by": "resume"})
                cmd = claude_cmd(slot, resume=conv.session)
                log(tab.name, f"session resumed: {conv.session} «{conv.title}», last written {clock(conv.at)}; "
                    "the checkout untouched")
            else:
                c, problems, note = prepare(tab)
                sid = str(uuid.uuid4())
                write_record(slot, {"session": sid, "open": True, "since": since, "by": "fresh"})
                if problems:
                    cmd = claude_cmd(slot, session=sid, first_turn=first_turn(tab, c, problems, note))
                    log(tab.name, "held, nothing touched: " + " | ".join(problems)
                        + f" — session {sid} started with a first turn on it")
                    notify(f"{tab.name}: work that is not on main",
                           f"Its session starts by looking at it.\n{problems[0][:300]}")
                else:
                    cmd = claude_cmd(slot, session=sid)
                    log(tab.name, f"session started on {c.main} at {c.head[:8]}: {sid}")
            signal.signal(signal.SIGALRM, lambda *_: check_hook(tab, since))
            signal.alarm(HOOK_WAIT_S)
            try:
                rc, secs = run_claude(slot, cmd)
            finally:
                signal.alarm(0)
            last = (rc, secs, time.time())
            rec = read_record(slot) or {"session": conv.session if conv is not None else sid}
            if rc == 0 or isinstance(rc, str):  # a clean exit, or no session at all
                rec.update(open=False, ended=time.time(), exit=rc)
                write_record(slot, rec)
                log(tab.name, f"session ended: {exit_text(rc)} after {dur(secs)}; {rec['session']} closed")
            elif conv is not None and secs < QUICK_S:
                rec.update(open=False, ended=time.time(), exit=rc, how="its resume did not hold")
                write_record(slot, rec)
                log(tab.name, f"could not resume {rec['session']}: {exit_text(rc)} after {dur(secs)}; "
                    "closed, a fresh session next")
                notify(f"{tab.name}: could not resume", f"«{conv.title}» ended ({exit_text(rc)}) {dur(secs)} "
                       f"after its resume; a fresh session instead. `claude --resume {rec['session']}` by hand "
                       f"in {slot} shows why.")
            else:
                log(tab.name, f"session ended: {exit_text(rc)} after {dur(secs)}; {rec['session']} stays "
                    "open, so its conversation comes back")
            quick = quick + 1 if secs < QUICK_S else 0
            if quick >= QUICK_MAX:
                log(tab.name, f"stopped: {QUICK_MAX} sessions ended within {QUICK_S} s of starting")
                notify(f"{tab.name}: stopped", f"{QUICK_MAX} sessions in a row ended within {QUICK_S} s; "
                       f"the last: {exit_text(rc)}. `claude` by hand in {slot} shows why.", "critical")
                if tab.stopped(last) == "quit":
                    return 0
                log(tab.name, "try again")
                quick, last = 0, None
    finally:
        log(tab.name, "tab closed")


# ---------------------------------------------------------------------------------------------
# slots NAME: the window, and slots NAME --status


def self_cmd() -> list[str]:
    s = os.environ.get("SLOTS_SELF")
    return [s] if s else [sys.executable, str(Path(__file__).resolve())]


def kitty_answers(addr: str) -> bool:
    try:
        return subprocess.run(["kitty", "@", "--to", addr, "ls"], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def open_slots(root: Path, name: str) -> int:
    con = Console()
    slots = slots_of(root, name)
    free = [s for s in slots if tab_pid(s) is None]
    names = ", ".join(s.name for s in free)
    if not free:
        con.print(f"slots · {name}: all {len(slots)} checkouts already have their tab")
        return 0
    addr = socket_of(root, name)
    if kitty_answers(addr):
        for s in free:
            r = subprocess.run(["kitty", "@", "--to", addr, "launch", "--type=tab", f"--cwd={s}",
                                *self_cmd(), "--run", str(s)], capture_output=True, text=True, timeout=15)
            if r.returncode != 0:
                con.print(f"[red]✗[/] slots · {name}: the open window refused a tab for {s.name}: {why(r)}")
                return 1
        con.print(f"slots · {name}: added a tab to the open window for {names}")
        return 0
    RUN.mkdir(parents=True, exist_ok=True)
    session = RUN / f"{slot_id(root / name)}.session"
    lines = [f"# slots · {name}: a tab per checkout (zaneyos ADR 0018)"]
    for i, s in enumerate(free):
        if i:
            lines.append("new_tab")
        lines.append("launch " + " ".join(shlex.quote(a) for a in [f"--cwd={s}", *self_cmd(), "--run", str(s)]))
        if i == 0:
            lines.append("focus")
    session.write_text("\n".join(lines) + "\n")
    errlog = RUN / f"{slot_id(root / name)}.kitty.log"
    try:
        with errlog.open("w") as err:
            subprocess.Popen(["kitty", "--listen-on", addr, "-o", "allow_remote_control=socket-only",
                              "-o", f"tab_title_template={TAB_TITLE}", "--session", str(session)],
                             start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=err, stderr=err)
    except OSError as e:
        con.print(f"[red]✗[/] slots · {name}: kitty did not start: {e}")
        return 1
    for _ in range(60):  # the window's own word that it is up: it answers on its socket
        if kitty_answers(addr):
            con.print(f"slots · {name}: opened a window with a tab each for {names}")
            return 0
        time.sleep(0.25)
    con.print(f"[red]✗[/] slots · {name}: kitty started, but its window never answered on {addr}; "
              f"kitty's own words are in {errlog}")
    return 1


def last_events(names: set[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    try:
        with LOG.open() as f:
            for line in f:
                parts = line.rstrip("\n").split("  ", 2)
                if len(parts) == 3 and parts[1] in names:
                    found[parts[1]] = f"{parts[0][11:16]} {parts[2]}"
    except FileNotFoundError:
        pass
    return found


def status(root: Path, name: str) -> int:
    con = Console()
    slots = slots_of(root, name)
    listed, clients = agents(), hypr_clients()
    events = last_events({s.name for s in slots})
    t = Table(box=box.SIMPLE_HEAVY, expand=True, header_style=f"bold {ACCENT}")
    for col in ("slot", "tab", "session", "checkout", "work", "comes back", "last event"):
        t.add_column(col, overflow="fold")
    for s in slots:
        tp = tab_pid(s)
        tab = Text(f"● pid {tp}", style="green") if tp else Text("— none", style="dim")
        sessions = []
        for pid in claude_pids(s):
            info = session_info(pid, listed, clients)
            mine = tp is not None and parent(pid) == tp
            sessions.append(f"{describe(info)}{'' if mine else ' (not this tab)'}")
        c = read_checkout(s)
        co = Text("✗ " + c.error, style="red") if c.error else Text(
            f"{c.branch or 'detached'} @ {c.head[:8]}" + (f", {len(c.dirty)} uncommitted" if c.dirty else ""))
        t.add_row(s.name, tab, "\n".join(sessions) or Text("—", style="dim"), co, verdict_text(c),
                  comes_back(read_record(s)), Text(events.get(s.name, "—"), style="dim"))
    con.print(header(f"slots · {name}", "accent", f"{len(slots)} checkouts in {root}"))
    con.print(t)
    con.print(Text("The work column reads each checkout as last fetched; a tab fetches before it acts. "
                   "Comes back: what the tab resumes when it next starts, if its session has not ended "
                   "cleanly by then; a fresh session otherwise. "
                   + ("" if listed is not None else "claude agents --json could not be read: session names are missing. "),
                   style="dim"))
    return 0


def comes_back(rec: dict | None) -> Text:
    if rec is None:
        return Text("— no record yet", style="dim")
    sid = rec["session"]
    if not rec.get("open"):
        how = rec.get("how") or (exit_text(rec["exit"]) if "exit" in rec else "")
        return Text(f"— fresh: {sid[:8]} closed{', ' + how if how else ''}, {clock(rec.get('ended'))}", style="dim")
    conv, why_not = conversation_of(sid)
    hook = "" if rec.get("reported") else " · its hook has not reported"
    if conv is None:
        return Text(f"— fresh: {sid[:8]} {why_not}{hook}", style="dim")
    return Text(f"↺ «{conv.title}» · {sid[:8]}{hook}", style="yellow" if hook else "green")


USAGE = """usage: slots NAME            one kitty window, a tab per checkout of NAME, each running a Claude session:
                             the one it had, unless that ended cleanly, else a fresh one
       slots NAME --status   each checkout: its tab, its session, its branch, whether its work is on main,
                             what its tab would bring back
       slots --run DIR       one checkout's loop: what each tab runs
       slots --hook RECORD   the SessionStart hook of the sessions a tab starts

NAME: a folder in {roots}, with its NAME-2, NAME-3, ... beside it;
ROOT/NAME when two roots hold it, or a path. zaneyos ADR 0018; the log: {log}"""


def usage() -> str:
    return USAGE.format(roots=", ".join(str(r) for r in ROOTS) or "(none: SLOTS_ROOTS is not set)", log=LOG)


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(usage())
        return 0 if argv else 2
    if argv[0] == "--run":
        if len(argv) != 2:
            print("slots: --run takes one checkout folder", file=sys.stderr)
            return 2
        return run_slot(Path(argv[1]).expanduser().resolve())
    if argv[0] == "--hook":
        if len(argv) != 2:
            print("slots: --hook takes one record file", file=sys.stderr)
            return 2
        return run_hook(Path(argv[1]))
    if argv[0].startswith("-") or len(argv) > 2 or (len(argv) == 2 and argv[1] != "--status"):
        print(f"slots: not understood: {' '.join(argv)}\n" + usage(), file=sys.stderr)
        return 2
    try:
        root, name = find_repo(argv[0])
    except Refusal as e:
        print(f"slots: {e}", file=sys.stderr)
        return 2
    return status(root, name) if len(argv) == 2 else open_slots(root, name)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception:  # a tab that dies silently shows nothing: its error stays on screen
        traceback.print_exc()
        if sys.stdin.isatty() and "--run" in sys.argv:
            input("\nslots failed: Enter closes this tab ")
        sys.exit(1)
