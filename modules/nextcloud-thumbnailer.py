"""nixsurfer Nextcloud thumbnailer — the no-download engine behind Dolphin's thumbnails (multi-account).

Execed by our KIO::ThumbnailCreator plugin (kio-nextcloud-thumbnail/, ADR-0014) with the freedesktop
`%i %o %s` argv. KIO runs that plugin in its `thumbnail` worker UN-sandboxed (unlike GNOME's bwrap'd
thumbnailers), so this script gets the file's REAL path and has network access. (Earlier it was driven
the same way by libfm-qt/PCManFM-Qt — ADR-0013 — and before that Tumbler; the script is deliberately
DE-independent.) One small script does it all, no placeholder/populator:

  • file under one of the on-demand mounts → ask THAT account's Nextcloud for its server-rendered preview
    (by fileId, a few KB) and write THAT, never reading the file itself (no download). A thumbnail costs a
    preview, never a file download. On failure we write nothing and exit non-zero; /etc/xdg/dolphinrc
    enables ONLY this plugin for the mount's image/video types (the file-reading built-ins are disabled),
    so there is NO fallback that would download — the file just shows a generic icon (one brief retry
    rides out a transient blip).
  • local / off-mount file → delegate to the stock thumbnailer (gdk-pixbuf / ffmpegthumbnailer).

Multi-account: the nix wrapper bakes NC_ACCOUNTS_FILE — a JSON array, one object per mount:
    {"mount": <mountPath>, "server": <serverUrl>, "user": <username>, "pwfile": <passwordFile>}
The file's realpath is matched (longest mount prefix) to pick the account; off all mounts → delegate.

Invoked as:  nixsurfer-nc-thumbnailer %i %o %s
Baked env (nix wrapper): NC_ACCOUNTS_FILE, NC_GDKPIXBUF, NC_FFMPEGTHUMB.
"""
import base64
import io
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from PIL import Image, PngImagePlugin

NS = {"d": "DAV:", "oc": "http://owncloud.org/ns"}
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".mpg", ".mpeg", ".wmv", ".3gp", ".flv"}
PROPFIND_BODY = (
    '<?xml version="1.0"?>'
    '<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">'
    '<d:prop><oc:fileid/></d:prop></d:propfind>'
).encode()


def env(name):
    return os.environ.get(name, "")


def load_accounts():
    """Parse NC_ACCOUNTS_FILE (a JSON array baked by the nix wrapper) into account dicts."""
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
                "user": a["user"],
                "pwfile": a["pwfile"],
            })
        except (KeyError, TypeError, AttributeError):
            continue
    return out


def select(real, accounts):
    """The account whose mount is the longest prefix of `real`, or None (off all mounts)."""
    best = None
    for a in accounts:
        m = a["mount"]
        if real == m or real.startswith(m + os.sep):
            if best is None or len(m) > len(best["mount"]):
                best = a
    return best


def auth_header(acct):
    pw = pathlib.Path(acct["pwfile"]).read_text(encoding="utf-8").strip()
    return "Basic " + base64.b64encode(f'{acct["user"]}:{pw}'.encode()).decode()


def http(acct, method, url, body=None, headers=None):
    hdr = {"Authorization": auth_header(acct)}
    if headers:
        hdr.update(headers)
    req = urllib.request.Request(url, data=body, method=method, headers=hdr)
    return urllib.request.urlopen(req, timeout=15)


def fileid_for(acct, relpath):
    """fileId of a mount-relative path via a Depth:0 PROPFIND, or None on any error."""
    base = f'{acct["server"]}/remote.php/dav/files/{acct["user"]}/'
    quoted = "/".join(urllib.parse.quote(p) for p in relpath.split("/"))
    try:
        with http(acct, "PROPFIND", base + quoted, PROPFIND_BODY,
                  {"Depth": "0", "Content-Type": "application/xml"}) as resp:
            xml = resp.read()
    except (urllib.error.URLError, OSError):
        return None
    try:
        node = ET.fromstring(xml).find(".//oc:fileid", NS)
    except ET.ParseError:
        return None
    return node.text if node is not None and node.text else None


def fetch_preview(acct, fileid, size):
    """Nextcloud's server-rendered preview (a few KB), or None. Never touches the file's bytes."""
    url = f'{acct["server"]}/index.php/core/preview?fileId={fileid}&x={size}&y={size}&a=1'
    try:
        with http(acct, "GET", url) as resp:
            return resp.read() if resp.status == 200 else None
    except (urllib.error.URLError, OSError):
        return None


def write_preview(raw, outfile, srcpath, size):
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
    except (OSError, SyntaxError):
        return False
    if max(im.size) > size:          # the server hands back previews LARGER than asked; a thumbnail
        im.thumbnail((size, size))    # must fit its freedesktop size-dir (<=128/256/512/1024)
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Thumb::URI", pathlib.Path(srcpath).as_uri())
    try:
        meta.add_text("Thumb::MTime", str(int(os.stat(srcpath).st_mtime)))  # stat = metadata, no download
    except OSError:
        pass
    try:
        im.save(outfile, "PNG", pnginfo=meta)
        return True
    except OSError:
        return False


def from_server(acct, srcpath, outfile, size):
    """Mount file → that account's server preview, never reading the file (no download). On failure write
    nothing and exit non-zero: /etc/xdg/dolphinrc enables only this plugin for the mount's image/video
    types, so there is no file-reading fallback to download — the file shows a generic icon. One brief
    retry rides out a transient blip."""
    rel = srcpath[len(acct["mount"]) + 1:]
    for attempt in range(2):
        fileid = fileid_for(acct, rel)
        if fileid:
            raw = fetch_preview(acct, fileid, size)
            if raw and write_preview(raw, outfile, srcpath, size):
                return 0
        if attempt == 0:
            time.sleep(0.4)  # one short retry to ride out a transient network blip
    return 1


def delegate(infile, outfile, size):
    """Local / off-mount file: use the stock thumbnailer (ffmpegthumbnailer for video, else gdk-pixbuf)."""
    if os.path.splitext(infile)[1].lower() in VIDEO_EXT:
        cmd = [env("NC_FFMPEGTHUMB"), "-i", infile, "-o", outfile, "-s", str(size)]
    else:
        cmd = [env("NC_GDKPIXBUF"), "-s", str(size), infile, outfile]
    try:
        return subprocess.run(cmd).returncode
    except OSError:
        return 1


def main():
    if len(sys.argv) < 4:
        return 64
    infile, outfile = sys.argv[1], sys.argv[2]
    try:
        size = int(sys.argv[3])
    except ValueError:
        size = 256
    real = os.path.realpath(infile)
    acct = select(real, load_accounts())
    if acct is not None:
        return from_server(acct, real, outfile, size)
    return delegate(infile, outfile, size)


if __name__ == "__main__":
    sys.exit(main())
