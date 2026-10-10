"""nc-ondemand-selftest — is the no-download promise in force on this machine, right now?

Each line is one question put to the piece that knows the answer, never to a config file that
merely should have produced it:

  mounted      /proc/self/mountinfo     the mount is there, and it is rclone's
  read cost    rclone --rc              the running mount's own parsed options
  slow path    KDE (nc-ondemand-probe)  the mount counts as a network file system
  png by name  Qt  (nc-ondemand-probe)  a PNG's type is settled by its name, without reading the file
  plugin       KDE (nc-ondemand-probe)  the plugin is installed and is what Dolphin may use
  preview      the server               one real thumbnail, fetched the way Dolphin's plugin does

A question that could not be asked says UNREAD, and UNREAD fails the run: silence is not a pass.
Run it inside the desktop session, so it sees what Dolphin sees.

  nc-ondemand-selftest               the checks above
  nc-ondemand-selftest --touched 10  what the mounts pulled into their cache in the last 10 minutes,
                                     from rclone's own records. Browse a folder in Dolphin first;
                                     afterwards this should list only files you opened yourself.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

OK, FAIL, UNREAD = "ok", "FAIL", "UNREAD"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".heic"}
MAX_PEEK_CHUNK = 1024 * 1024   # a first range request bigger than this makes a peek expensive again
PLUGIN = "ncondemandthumbnail"

results = []


def say(verdict, account, check, detail):
    results.append(verdict)
    print(f"{verdict:9}{account:12}{check:13}{detail}")


def rc(addr, call):
    req = urllib.request.Request(f"http://{addr}/{call}", data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=4) as resp:
        return json.load(resp)


def probe(*args):
    """Rows of nc-ondemand-probe's tab-separated answer."""
    run = subprocess.run([os.environ["NC_PROBE"], *args], capture_output=True, text=True, timeout=15)
    if run.returncode != 0:
        raise RuntimeError(run.stderr.strip() or f"probe exited {run.returncode}")
    return [line.split("\t") for line in run.stdout.splitlines()]


def mount_fstype(path):
    """The file system type mounted exactly at `path`, or None."""
    real = os.path.realpath(path)
    found = None
    with open("/proc/self/mountinfo", encoding="utf-8") as fh:
        for line in fh:
            left, _, right = line.partition(" - ")
            # mountinfo writes space, tab, newline and backslash as \ooo octal escapes
            point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), left.split(" ")[4])
            if point == real:
                found = right.split(" ")[0]   # the last mount on a point is the visible one
    return found


def sample_images(mount, want=3, max_entries=4000, max_depth=4):
    """A few image files near the top of the mount. Listing is metadata; nothing is opened."""
    found, seen, queue = [], 0, [(mount, 0)]
    while queue and len(found) < want and seen < max_entries:
        folder, depth = queue.pop(0)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue
        taken = False   # one per folder: a folder the server cannot preview must not use up every try
        for entry in entries:
            seen += 1
            if entry.name.startswith("."):
                continue
            if entry.is_dir(follow_symlinks=False):
                if depth < max_depth:
                    queue.append((entry.path, depth + 1))
            elif not taken and os.path.splitext(entry.name)[1].lower() in IMAGE_EXT:
                found.append(entry.path)
                taken = True
    return found


def check_preview(name, mount):
    samples = sample_images(mount)
    if not samples:
        say(UNREAD, name, "preview", "no image file within reach of the mount's top folders")
        return
    reasons = []
    for path in samples:
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "thumb.png")
            started = time.monotonic()
            try:
                run = subprocess.run([os.environ["NC_THUMBNAILER"], path, out, "256"],
                                     capture_output=True, text=True, timeout=8)
            except subprocess.TimeoutExpired:
                reasons.append("the helper did not return within 8 s")
                continue
            took = int((time.monotonic() - started) * 1000)
            try:
                with open(out, "rb") as fh:
                    is_png = fh.read(8) == b"\x89PNG\r\n\x1a\n"
            except OSError:
                is_png = False
            if run.returncode == 0 and is_png:
                say(OK, name, "preview", f"{took} ms for {os.path.relpath(path, mount)}")
                return
            reasons.append(run.stderr.strip().splitlines()[-1] if run.stderr.strip() else f"helper exited {run.returncode}")
    say(FAIL, name, "preview", f"none of {len(samples)} sample(s) got a thumbnail; last reason: {reasons[-1]}")


def check_account(acct):
    name, mount = acct.get("name", "?"), acct["mount"]

    fstype = mount_fstype(mount)
    if fstype != "fuse.rclone":
        say(FAIL, name, "mounted", f"{mount} is {'not a mount point' if fstype is None else fstype}")
        for check in ("read cost", "slow path", "preview"):
            say(UNREAD, name, check, "not asked: the mount is not there")
        return
    say(OK, name, "mounted", f"fuse.rclone at {mount}")

    try:
        opts = rc(acct["rc"], "options/get")
        buffer_size, chunk = opts["main"]["BufferSize"], opts["vfs"]["ChunkSize"]
        cheap = buffer_size == 0 and 0 < chunk <= MAX_PEEK_CHUNK
        say(OK if cheap else FAIL, name, "read cost", f"buffer-size {buffer_size}, first chunk {chunk} bytes"
            + ("" if cheap else "  (a peek at a file pulls megabytes)"))
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as e:
        say(UNREAD, name, "read cost", f"rclone --rc at {acct.get('rc')} did not answer ({e})")

    try:
        row = probe("slow", mount)[0]
        say(OK if row[1] == "slow" else FAIL, name, "slow path", f"KDE sees {row[2]}"
            + ("" if row[1] == "slow" else "  (folder previews will read files in subfolders)"))
    except (OSError, RuntimeError, IndexError, subprocess.TimeoutExpired) as e:
        say(UNREAD, name, "slow path", f"probe failed ({e})")

    check_preview(name, mount)


def check_session():
    try:
        row = probe("mime", "picture.png")[0]
        by_name = row[1] == "by-name" and row[2] == "image/png"
        say(OK if by_name else FAIL, "-", "png by name", f"picture.png is {row[2]}, decided {row[1]}"
            + ("" if by_name else "  (Qt reads the head of every PNG a folder shows)"))
    except (OSError, RuntimeError, IndexError, subprocess.TimeoutExpired) as e:
        say(UNREAD, "-", "png by name", f"probe failed ({e})")

    try:
        rows = {row[0]: row[1] if len(row) > 1 else "" for row in probe("plugins")}
        installed = set(filter(None, rows["installed"].split(",")))
        allowed = set(filter(None, rows["allowed"].split(",")))
        expected = set(filter(None, os.environ.get("NC_EXPECT_PLUGINS", "").split(",")))
        if PLUGIN not in installed:
            say(FAIL, "-", "plugin", f"{PLUGIN} is not among the installed thumbnail plugins")
        elif allowed != expected:
            say(FAIL, "-", "plugin", f"Dolphin may use {sorted(allowed) or 'every plugin'}, expected {sorted(expected)}")
        else:
            lock = "locked" if rows.get("allowed-immutable") == "yes" else "user-changeable"
            say(OK, "-", "plugin", f"installed; Dolphin may use {','.join(sorted(allowed))} ({lock})")
    except (OSError, RuntimeError, KeyError, subprocess.TimeoutExpired) as e:
        say(UNREAD, "-", "plugin", f"probe failed ({e})")


def touched(accounts, minutes):
    """What each mount's cache gained lately, read from rclone's per-file records."""
    since = time.time() - minutes * 60
    status = 0
    for acct in accounts:
        name = acct.get("name", "?")
        try:
            meta_root = rc(acct["rc"], "vfs/stats")["diskCache"]["pathMeta"]
            if not os.path.isdir(meta_root):
                raise OSError(f"{meta_root} is not a directory")
        except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as e:
            print(f"{UNREAD:9}{name:12}cannot read the cache records ({e})")
            status = 1
            continue
        rows = []
        for folder, _, files in os.walk(meta_root):
            for fname in files:
                path = os.path.join(folder, fname)
                try:
                    if os.stat(path).st_mtime < since:
                        continue
                    with open(path, encoding="utf-8") as fh:
                        meta = json.load(fh)
                except (OSError, ValueError):
                    continue
                size = meta.get("Size", 0) or 0
                have = sum(r.get("Size", 0) for r in meta.get("Rs") or [])
                rows.append((os.path.relpath(path, meta_root), size, have))
        if not rows:
            print(f"{OK:9}{name:12}nothing pulled into the cache in the last {minutes} min")
        for rel, size, have in sorted(rows):
            part = "whole file" if size and have >= size else f"{have / 1e6:.2f} of {size / 1e6:.1f} MB"
            print(f"{'touched':9}{name:12}{part:22}{rel}")
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--touched", type=int, metavar="MINUTES",
                        help="list what the mounts pulled into their cache in the last MINUTES")
    args = parser.parse_args()
    try:
        with open(os.environ["NC_ACCOUNTS_FILE"], encoding="utf-8") as fh:
            accounts = json.load(fh)
    except (OSError, ValueError, KeyError) as e:
        print(f"{UNREAD}: cannot read the account table ({e})")
        return 1
    if args.touched is not None:
        return touched(accounts, args.touched)
    if not accounts:
        say(UNREAD, "-", "accounts", "no account is declared")
    check_session()
    for acct in accounts:
        check_account(acct)
    bad = [r for r in results if r != OK]
    print(f"\n{'PASS' if not bad else 'FAIL'}: {len(results) - len(bad)} of {len(results)} checks ok")
    return 0 if not bad else 1


if __name__ == "__main__":
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)   # `| head` ends the run quietly
    sys.exit(main())
