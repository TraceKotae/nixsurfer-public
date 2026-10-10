"""nc-ondemand-thumbnailer — thumbnails for on-demand Nextcloud mounts without downloading the file.

Execed by the KIO plugin (kio-thumbnail/) with the freedesktop argv:

    nc-ondemand-thumbnailer <input-path> <output-png> <size-px>

  * a file under a declared mount -> ONE request for that account's server-rendered preview
    (core/preview.png by path, a few KB). The file itself is never opened; it is only stat()ed, and
    stat is metadata, not a download.
  * any other file -> the stock thumbnailer (gdk-pixbuf / ffmpegthumbnailer), which reads it.

Time: KIO abandons a thumbnail 5 s after asking for it and then kills its worker (kio
filepreviewjob.cpp), so everything here finishes inside DEADLINE. The plugin shim kills this process
a little later still, which covers a hang no Python signal handler can interrupt (a stuck resolver).

Failure: one line on stderr saying why (the shim forwards it into the worker's log), exit 1, nothing
written, so the file shows its generic icon. Nothing is remembered: the server answers 404 both for
"no preview for this file" and for "this file is not uploaded yet", so a remembered failure would keep
a freshly copied photo without its thumbnail. A failing file costs one request per visit.

Accounts: NC_ACCOUNTS_FILE is a JSON array, one object per mount:
    {"mount": <path>, "server": <base url>, "login": <auth login>, "pwfile": <app-password file>}
Baked by the nix wrapper: NC_ACCOUNTS_FILE, NC_GDKPIXBUF, NC_FFMPEGTHUMB.
"""
import base64
import io
import json
import os
import pathlib
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image, PngImagePlugin

NAME = "nc-ondemand-thumbnailer"
DEADLINE = 3.5       # seconds for the whole run; KIO's own limit is 5
RETRY_WINDOW = 1.5   # a failure this early in the run is worth one more try
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".mpg", ".mpeg", ".wmv", ".3gp", ".flv"}


class Failed(Exception):
    """A reason this file gets no thumbnail; `transient` marks the ones worth a second try."""

    def __init__(self, reason, transient=False):
        super().__init__(reason)
        self.transient = transient


class OutOfTime(Exception):
    """Raised by the alarm. Deliberately not an OSError, so no I/O handler below can swallow it."""


def env(name):
    return os.environ.get(name, "")


def load_accounts():
    """NC_ACCOUNTS_FILE as account dicts. An unreadable table means no mounts: everything delegates."""
    try:
        with open(env("NC_ACCOUNTS_FILE"), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    out = []
    for a in data:
        try:
            out.append({
                "mount": os.path.realpath(a["mount"]),
                "server": a["server"].rstrip("/"),
                # The login the app password is bound to. Older tables name it "user".
                "login": a.get("login") or a["user"],
                "pwfile": a["pwfile"],
            })
        except (KeyError, TypeError, AttributeError):
            continue
    return out


def select(real, accounts):
    """The account whose mount is the longest prefix of `real`, or None (off every mount)."""
    best = None
    for a in accounts:
        m = a["mount"]
        if real == m or real.startswith(m + os.sep):
            if best is None or len(m) > len(best["mount"]):
                best = a
    return best


def fetch_preview(acct, relpath, size, timeout):
    """The server-rendered preview's bytes. One request; the file on the mount is not touched."""
    try:
        pw = pathlib.Path(acct["pwfile"]).read_text(encoding="utf-8").strip()
    except OSError as e:
        raise Failed(f"app password unreadable ({e.strerror})") from e
    query = urllib.parse.urlencode({"file": "/" + relpath, "x": size, "y": size, "a": 1, "forceIcon": 0})
    req = urllib.request.Request(
        f'{acct["server"]}/index.php/core/preview.png?{query}',
        headers={"Authorization": "Basic " + base64.b64encode(f'{acct["login"]}:{pw}'.encode()).decode()})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise Failed("server has no preview (HTTP 404)") from e
        raise Failed(f"server answered HTTP {e.code}", transient=e.code >= 500) from e
    except (urllib.error.URLError, OSError) as e:
        raise Failed(f"request failed ({getattr(e, 'reason', e)})", transient=True) from e


def write_png(raw, outfile, srcpath, size):
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
    except (OSError, SyntaxError) as e:
        raise Failed("server sent something that is not an image") from e
    if im.mode not in ("RGB", "RGBA"):
        # keep transparency where the preview has it, instead of flattening it to black
        im = im.convert("RGBA" if "A" in im.mode or "transparency" in im.info else "RGB")
    if max(im.size) > size:          # the server hands back previews LARGER than asked; a thumbnail
        im.thumbnail((size, size))    # must fit its freedesktop size directory (<=128/256/512/1024)
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Thumb::URI", pathlib.Path(srcpath).as_uri())
    try:
        meta.add_text("Thumb::MTime", str(int(os.stat(srcpath).st_mtime)))  # stat = metadata, no download
    except OSError:
        pass
    try:
        im.save(outfile, "PNG", pnginfo=meta)
    except OSError as e:
        raise Failed(f"cannot write the thumbnail ({e.strerror})") from e


def from_server(acct, srcpath, outfile, size, started):
    relpath = srcpath[len(acct["mount"]) + 1:]
    for attempt in (1, 2):
        try:
            write_png(fetch_preview(acct, relpath, size, DEADLINE - 0.5), outfile, srcpath, size)
            return 0
        except Failed as e:
            if attempt == 1 and e.transient and time.monotonic() - started < RETRY_WINDOW:
                time.sleep(0.3)
                continue
            print(f"{NAME}: {e}: {srcpath}", file=sys.stderr)
            return 1
    return 1


def delegate(infile, outfile, size):
    """A file on no mount: the stock thumbnailer (ffmpegthumbnailer for video, else gdk-pixbuf)."""
    if os.path.splitext(infile)[1].lower() in VIDEO_EXT:
        cmd = [env("NC_FFMPEGTHUMB"), "-i", infile, "-o", outfile, "-s", str(size)]
    else:
        cmd = [env("NC_GDKPIXBUF"), "-s", str(size), infile, outfile]
    try:
        return subprocess.run(cmd, timeout=DEADLINE - 0.3).returncode
    except subprocess.TimeoutExpired:
        print(f"{NAME}: local thumbnailer took too long: {infile}", file=sys.stderr)
        return 1
    except OSError:
        return 1


def out_of_time(signum, frame):
    raise OutOfTime


def main():
    if len(sys.argv) < 4:
        return 64
    infile, outfile = sys.argv[1], sys.argv[2]
    try:
        size = int(sys.argv[3])
    except ValueError:
        size = 256
    started = time.monotonic()
    signal.signal(signal.SIGALRM, out_of_time)
    signal.setitimer(signal.ITIMER_REAL, DEADLINE)
    try:
        real = os.path.realpath(infile)
        acct = select(real, load_accounts())
        if acct is not None:
            return from_server(acct, real, outfile, size, started)
        return delegate(infile, outfile, size)
    except OutOfTime:
        print(f"{NAME}: gave up after {DEADLINE} s: {infile}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
