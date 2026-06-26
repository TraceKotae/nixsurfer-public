"""nixsurfer-update — login-triggered, consented system update (the user-facing half).

Runs as the user at every Plasma login, and manually from any terminal. It owns the UX:
a boot-settle countdown (kills the startup race), a network gate, the consent prompt,
and surfacing the build via nix-output-monitor. Every PRIVILEGED step — the git pull with
the read-only deploy key, the build/activate/rollback, the fleet-logs ledger — runs in the
root wrapper `nixsurfer-update-priv`, invoked passwordlessly via sudo. (ADR-0003/0004.)

Style mirrors ~/zaneyos/modules/home/nc-repo-sync.py. PATH for sudo/systemctl is injected by
the nix wrapper; the privileged wrapper signals via exit codes (0 ok · 2 reboot-pending · 1 fail).
"""
from __future__ import annotations

import datetime
import re
import socket
import subprocess
import sys
import termios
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
RENOVATE_WEEKDAY = 4  # Fri — the weekly auto-bump day shown to the user; keep in sync with .github/workflows/renovate.yml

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
    """A dim one-liner: package age + the weekly auto-refresh cadence. None if undeterminable.
    'days old' advances until a Renovate bump lands and the system rebuilds, then resets — so it
    reads as 'days since the last package update'. The gap this closes: ADR-0015."""
    d = _nixpkgs_date()
    if d is None:
        return None
    today = datetime.date.today()
    age = (today - d).days
    nxt = (RENOVATE_WEEKDAY - today.weekday()) % 7 or 7  # days to the next auto-bump (next week if today is it)
    return f"[dim]packages {age}d old (nixpkgs {d.isoformat()}) · auto-refresh weekly · next in {nxt}d[/]"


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
    """`sudo -n nixsurfer-update-priv <args>`. capture=False inherits the tty (for nom)."""
    cmd = ["sudo", "-n", PRIV, *args]
    if not capture:
        return subprocess.run(cmd).returncode, "", ""
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, p.stdout, p.stderr


def confirm(question: str, default: bool = True) -> bool:
    """Single-keypress y/n — no Enter needed (Enter still accepts the default). Falls back to a
    line prompt when stdin isn't a tty (smoke tests, pipes)."""
    if not console.is_terminal or not sys.stdin.isatty():
        return Confirm.ask(question, default=default, console=console)
    hint = "[Y/n]" if default else "[y/N]"
    console.print(f"{question} {hint} ", end="", markup=False)
    fd = sys.stdin.fileno()
    try:
        old = termios.tcgetattr(fd)
    except termios.error:
        return Confirm.ask(question, default=default, console=console)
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


# ── main ──────────────────────────────────────────────────────────────────────
def main() -> None:
    console.print(box(Text.from_markup("[bold]nixsurfer[/] · system update"), "·", "magenta"))
    fl = freshness_line()
    if fl:
        console.print("  " + fl)

    settle(SETTLE_SECS)
    if not wait_online(NET_TIMEOUT):
        bye(0)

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
    if not confirm("  Install now?", default=True):
        console.print(box("skipped — it'll be offered again next login", "nixsurfer", "dim"))
        bye(0)

    console.rule("[bold]building & activating[/]")
    rc, _, _ = priv("apply", capture=False)  # inherits the tty → live nom build view + activation
    console.rule()

    if rc == 0:
        console.print(box("[green]✓ done — system updated[/]", "nixsurfer", "green"))
        bye(0)
    if rc == 2:
        console.print(box("[bold]a new kernel was staged[/] — a reboot is needed to load it", "nixsurfer", "cyan"))
        if confirm("  Reboot now?", default=True):
            priv("reboot", capture=False)
        else:
            console.print(box("reboot when you're ready (the new kernel is staged)", "nixsurfer", "dim"))
            bye(0)
    else:
        console.print(box("[red]✗ update did not complete[/] — the previous generation is still active "
                          "(details above and in the fleet log)", "nixsurfer", "red"))
        bye(1, secs=20)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
