"""nixsurfer-unlock — open nixsurfer's credential store with one YubiKey touch (ADR-0022).

The login orchestrator's first step (modules/boot-orchestrator.py, with --ask), vault-sync's when
a vault is picked with the store closed, and by hand any time. The store is a LUKS2 file opened
through a YubiKey's FIDO2 side and mounted in place over the directories that hold
credentials; NetBird starts with it. What the store holds and how it mounts is declared in
modules/credential-store.nix — this program asks systemd for the target and reports what it did.
Every name it uses arrives from that module through the environment, so no path or unit name is
spelled twice.

Unlike NixMain's (zaneyos modules/core/credential-store), no wait loop for a key: on a tablet the
key being plugged in IS the intent — no key means an ordinary keyless login, not a problem to wait
out, and it is never asked about. With a key in, --ask asks first, as NixMain's does (ADR-0029):
y or Enter unlocks, n leaves the store closed, and an attempt that did not open it asks again — so a
login nobody is watching waits at the question instead of requesting a touch nobody gives (NixMain
missed it on 3 of 12 boots before it asked: zaneyos ADR 0001). Since ADR-0028 KWallet lives in the
store, and its daemons start at login, before the store — so, as NixMain does with its keyring, a
fresh open stops them (only processes that are KWallet's) and wakes fresh ones over D-Bus, which
read the wallet in the store.

Exit codes (the login orchestrator's contract, ADR-0029):
  0   the store is open — now, or it already was
  10  open, but something around it needs a look, named on screen: a unit that did not start, the
      wallet not listed, a mountpoint not immutable
  2   the store stays closed, and that is fine: no YubiKey attached (a normal login; nothing is
      wrong), or n at the question. The orchestrator skips every step that needs the store
  1   refused — a plain-disk mountpoint is not empty or could not be read (a credential may have
      been written to the plain disk) — or, without --ask, systemd could not open the store
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import termios
import time
import tty

from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text

TARGET = os.environ["NIXSURFER_STORE_TARGET"]
CRYPT_UNIT = os.environ["NIXSURFER_STORE_CRYPT_UNIT"]
MOUNTPOINTS = os.environ["NIXSURFER_STORE_MOUNTPOINTS"].split(":")
WANTS = os.environ["NIXSURFER_STORE_WANTS"].split(":")
USER_UNITS = [u for u in os.environ["NIXSURFER_STORE_USER_UNITS"].split(":") if u]
WALLET_DIR = os.environ["NIXSURFER_STORE_WALLET_DIR"]

ACCENT = "#87d7d7"
OPEN_TIMEOUT = 120  # seconds for systemd to open and mount the store; the touch happens inside
# KWallet's daemons by the bus names they own (measured on KWallet 6.26: ksecretd holds the Secret
# Service, kwalletd6 the KWallet API) and the names their wrapped binaries run under. Each is woken
# again through a name D-Bus can activate: kwalletd6 its own, ksecretd secretservicecompat.
WALLET_DAEMONS = (("org.kde.kwalletd6", "kwalletd6", "org.kde.kwalletd6"),
                  ("org.freedesktop.secrets", "ksecretd", "org.kde.secretservicecompat"))
WALLET = "kdewallet"

console = Console()


def run(argv: list[str], timeout: float | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=timeout)
        return p.returncode, p.stdout
    except FileNotFoundError:
        return 127, f"not found on PATH: {argv[0]}\n"
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout:.0f}s: {' '.join(argv)}\n"


def header() -> Panel:
    title = Text("nixsurfer-unlock", style=f"bold {ACCENT}")
    badge = Text(" ● credential store ", style=f"bold black on {ACCENT}")
    return Panel(Group(Align.center(title), Align.center(badge)),
                 box=box.HEAVY, border_style=ACCENT, padding=(1, 2))


def box_panel(text: str, title: str, border: str) -> Panel:
    return Panel(Text(text), title=f"[bold]{title}[/]", title_align="left",
                 border_style=border, padding=(0, 1))


def say(glyph: str, style: str, msg: str) -> None:
    console.print(Text.from_markup(f"   [{style}]{glyph}[/] {msg}"))


def ask(question: str) -> bool:
    """One keypress, as long as it takes: y or Enter → True, n → False; other keys are ignored,
    and keys pressed before the question do not answer it. False without a terminal to ask on.
    NixMain's (zaneyos nixmain-unlock.py)."""
    if not sys.stdin.isatty():
        say("⏭", "grey50", "no terminal to ask on")
        return False
    console.print(Text.from_markup(f"   [bold {ACCENT}]?[/] {question}  "
                                   "[dim]y / Enter = unlock · n = continue without it[/]  "), end="")
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    try:
        termios.tcflush(fd, termios.TCIFLUSH)
        while True:
            key = os.read(fd, 1).lower()
            if key in (b"y", b"\r", b"\n", b"n", b""):  # b"" = the terminal went away
                break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    yes = key in (b"y", b"\r", b"\n")
    console.print(Text("yes" if yes else "no", style="bold"))
    return yes


def is_open() -> bool:
    return run(["systemctl", "is-active", "--quiet", TARGET], timeout=10)[0] == 0


def key_present() -> bool | None:
    """True/False from libfido2's device list; None when the list could not be read."""
    rc, out = run(["fido2-token", "-L"], timeout=10)
    if rc != 0:
        return None
    return any(ln.startswith("/dev/") for ln in out.splitlines())


def check_mountpoints() -> tuple[list[str], list[str]]:
    """Each plain-disk mountpoint must be an empty directory, and should be immutable.

    Returns (refusals, warnings). A directory that could not be read is a refusal — unread is
    never fine. An already-mounted path is skipped: its plain directory lies underneath."""
    refused: list[str] = []
    warned: list[str] = []
    for p in MOUNTPOINTS:
        if os.path.ismount(p):
            continue
        try:
            entries = sorted(os.listdir(p))
        except OSError as e:
            refused.append(f"{p} — could not read it ({e.strerror})")
            continue
        if entries:
            shown = ", ".join(entries[:5]) + (" …" if len(entries) > 5 else "")
            refused.append(f"{p} — not empty: {shown}")
            continue
        rc, out = run(["lsattr", "-d", p], timeout=10)
        fields = out.split()
        if rc != 0 or not fields:
            warned.append(f"{p} — immutable flag unread: {out.strip()}")
        elif "i" not in fields[0]:
            warned.append(f"{p} — not immutable (chattr +i, ADR-0022)")
    return refused, warned


def open_store() -> bool:
    console.print(box_panel("Touch your YubiKey when it blinks.", "touch", ACCENT))
    # journalctl --since reads THIS box's timezone, and so does strftime — same clock.
    # Scoping to the attempt matters: `-b` alone shows the whole boot, so a unit that did
    # NOT re-run hands back its predecessor's tidy success while we report a failure.
    since = time.strftime("%Y-%m-%d %H:%M:%S")
    argv = ["systemctl", "start", TARGET]
    if sys.stdout.isatty():
        with console.status("[cyan]opening the store…", spinner="dots"):
            rc, out = run(argv, timeout=OPEN_TIMEOUT)
    else:
        rc, out = run(argv, timeout=OPEN_TIMEOUT)
    if rc == 0 and is_open():
        return True
    # the witness is the unlock unit's own journal, scoped to THIS attempt
    _, journal = run(["journalctl", "-b", "--since", since, "-u", CRYPT_UNIT,
                      "-n", "6", "--no-pager", "-o", "cat"], timeout=10)
    if not journal.strip():
        journal = ("the unlock unit logged nothing since this attempt, so systemd did not re-run\n"
                   "it. That is what a volume detached behind systemd's back looks like: the\n"
                   "unit is RemainAfterExit and still reads active while /dev/mapper is empty.\n"
                   f"Resync it with: systemctl stop {CRYPT_UNIT}")
    console.print(box_panel(f"{out.strip()}\n{journal.strip()}".strip(),
                            f"could not open the store (exit {rc})", "red"))
    return False


def after_open() -> list[str]:
    """Start what waited for the store. Idempotent — also runs when it was already open.

    The Nextcloud user units are skipped at a keyless login by their
    ConditionPathIsMountPoint, so this is their first start, not a restart."""
    notes: list[str] = []
    for unit in USER_UNITS:
        rc, out = run(["systemctl", "--user", "start", unit], timeout=60)
        if rc != 0:
            notes.append(f"{unit} did not start: {out.strip()}")
    for unit in WANTS:
        if run(["systemctl", "is-active", "--quiet", unit], timeout=10)[0] != 0:
            notes.append(f"{unit} is not running")
    return notes


def bus_pid(name: str) -> int | None:
    rc, out = run(["busctl", "--user", "call", "org.freedesktop.DBus", "/org/freedesktop/DBus",
                   "org.freedesktop.DBus", "GetConnectionUnixProcessID", "s", name], timeout=10)
    words = out.split()
    return int(words[1]) if rc == 0 and len(words) == 2 and words[1].isdigit() else None


def restart_wallet() -> list[str]:
    """KWallet's daemons started at login, before the store, and read the empty plain-disk folder
    under the wallet's bind. Stop each — only after checking it IS KWallet's — and wake a fresh one,
    which reads the wallet in the store; then ask kwalletd6 whether it sees it. Returns notes."""
    notes: list[str] = []
    for name, binary, _ in WALLET_DAEMONS:
        pid = bus_pid(name)
        if pid is None:
            continue  # not running: the first request starts it, reading the store
        try:
            exe = os.path.basename(os.readlink(f"/proc/{pid}/exe"))
        except OSError as e:
            notes.append(f"{name}: pid {pid} unread ({e.strerror}) — not stopped; a relogin reads the wallet")
            continue
        if exe not in (binary, f".{binary}-wrapped"):
            notes.append(f"{name} is held by {exe}, not KWallet's {binary} — not stopped")
            continue
        os.kill(pid, 15)
        for _ in range(50):
            if bus_pid(name) is None:
                break
            time.sleep(0.1)
        else:
            notes.append(f"{name}: {binary} did not let go of the name — the wallet may not be read")
    for _, _, wake in WALLET_DAEMONS:
        run(["busctl", "--user", "call", wake, "/", "org.freedesktop.DBus.Peer", "Ping"], timeout=20)
    rc, out = run(["busctl", "--user", "call", "org.kde.kwalletd6", "/modules/kwalletd6",
                   "org.kde.KWallet", "wallets"], timeout=20)
    if rc != 0 or f'"{WALLET}"' not in out:
        notes.append(f"KWallet does not list {WALLET} after the restart: {out.strip() or f'exit {rc}'}")
    return notes


def finish(notes: list[str]) -> int:
    """10 when there is anything to look at — each note is on screen — else 0."""
    for n in notes:
        say("↑", "yellow", n)
    return 10 if notes else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="open nixsurfer's credential store (ADR-0022)")
    ap.add_argument("--ask", action="store_true",
                    help="with a YubiKey plugged in, ask first (y / Enter unlocks, n leaves the store "
                         "closed: exit 2) and ask again after an attempt that did not open it — the "
                         "login orchestrator's way. With no key nothing is asked")
    args = ap.parse_args()

    if is_open():
        console.print(header())
        say("✓", "green", "store already open")
        return finish(after_open())

    found = key_present()
    if found is False:
        say("·", "dim", "no YubiKey — the credential store stays closed (nixsurfer-unlock opens it)")
        return 2
    console.print(header())
    question = "unlock the credential store now?"
    while True:
        if args.ask and not ask(question):
            say("⏭", "grey50", "the store stays closed — nixsurfer-unlock opens it")
            return 2
        question = "try again?"
        if found is None:
            say("↑", "yellow", "could not list FIDO2 devices — trying to open anyway")

        refused, warned = check_mountpoints()
        if refused:
            console.print(box_panel("\n".join(refused), "refused — a plain-disk mountpoint is not clean", "red"))
            say("✗", "red", "something may have written a credential to the plain disk: "
                "see ADR-0022, clear the path, then run nixsurfer-unlock again")
            return 1

        if open_store():
            break
        if not args.ask:
            return 1
        found = key_present()  # the key may have gone with the attempt: no key is still no question
        if found is False:
            say("·", "dim", "the YubiKey is gone — the credential store stays closed")
            return 2
    say("✓", "green", "store open")
    # before the user units: the desktop client reads its login from the wallet when it starts
    wallet = restart_wallet() if os.path.ismount(WALLET_DIR) else [f"{WALLET_DIR} is not mounted"]
    return finish(wallet + after_open() + warned)


if __name__ == "__main__":
    sys.exit(main())
