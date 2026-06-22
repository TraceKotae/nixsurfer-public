"""nixsurfer Nextcloud thumbnailer for Tumbler (Thunar's thumbnail service).

Unlike GNOME, Tumbler runs .thumbnailer Exec commands UN-sandboxed: this script gets the file's
REAL path and has network access. And tumbler.rc tells every BUILT-IN thumbnailer to Exclude the
mount, so on the Nextcloud mount THIS is the only thumbnailer Tumbler will run — no built-in ever
reads (downloads) a mounted file. So one small script does it all, no placeholder/populator:

  • file under the mount → ask Nextcloud for its server-rendered preview (by fileId, a few KB) and
    write THAT, never reading the file itself (no download). On any failure → a "cloud" placeholder
    written WITHOUT a Thumb::MTime, so the next folder view retries (self-healing). We never read
    the source on the mount, so a thumbnail costs a preview, never a file download.
  • local file (defensive — tumbler.rc means built-ins normally handle these) → delegate to the
    stock thumbnailer.

Invoked by Tumbler as:  nixsurfer-nc-thumbnailer %i %o %s
Baked env (nix wrapper): NC_MOUNT, NC_SERVER, NC_USER, NC_PASSWORD_FILE, NC_PLACEHOLDER_DIR,
                         NC_GDKPIXBUF, NC_FFMPEGTHUMB.
"""
import base64
import io
import os
import pathlib
import shutil
import subprocess
import sys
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


def auth_header():
    pw = pathlib.Path(env("NC_PASSWORD_FILE")).read_text(encoding="utf-8").strip()
    return "Basic " + base64.b64encode(f'{env("NC_USER")}:{pw}'.encode()).decode()


def http(method, url, body=None, headers=None):
    hdr = {"Authorization": auth_header()}
    if headers:
        hdr.update(headers)
    req = urllib.request.Request(url, data=body, method=method, headers=hdr)
    return urllib.request.urlopen(req, timeout=15)


def fileid_for(relpath):
    """fileId of a mount-relative path via a Depth:0 PROPFIND, or None on any error."""
    server = env("NC_SERVER").rstrip("/")
    base = f'{server}/remote.php/dav/files/{env("NC_USER")}/'
    quoted = "/".join(urllib.parse.quote(p) for p in relpath.split("/"))
    try:
        with http("PROPFIND", base + quoted, PROPFIND_BODY,
                  {"Depth": "0", "Content-Type": "application/xml"}) as resp:
            xml = resp.read()
    except (urllib.error.URLError, OSError):
        return None
    try:
        node = ET.fromstring(xml).find(".//oc:fileid", NS)
    except ET.ParseError:
        return None
    return node.text if node is not None and node.text else None


def fetch_preview(fileid, size):
    """Nextcloud's server-rendered preview (a few KB), or None. Never touches the file's bytes."""
    server = env("NC_SERVER").rstrip("/")
    url = f"{server}/index.php/core/preview?fileId={fileid}&x={size}&y={size}&a=1"
    try:
        with http("GET", url) as resp:
            return resp.read() if resp.status == 200 else None
    except (urllib.error.URLError, OSError):
        return None


def placeholder_for(size):
    """Largest baked "cloud" placeholder <= the requested size, or None if none are baked."""
    pdir = env("NC_PLACEHOLDER_DIR")
    try:
        sizes = sorted(int(n[:-4]) for n in os.listdir(pdir) if n.endswith(".png") and n[:-4].isdigit())
    except OSError:
        return None
    if not sizes:
        return None
    pick = sizes[0]
    for s in sizes:
        if s <= size:
            pick = s
    return os.path.join(pdir, f"{pick}.png")


def write_cloud_icon(outfile, size):
    """Fail-safe: copy a cloud placeholder (no Thumb::MTime ⇒ re-tried on the next folder view)."""
    src = placeholder_for(size)
    if src:
        try:
            shutil.copyfile(src, outfile)
            return 0
        except OSError:
            pass
    return 1  # nothing written; Tumbler shows the generic icon — still no file download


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


def from_server(srcpath, mount, outfile, size):
    """Mount file → server preview, never reading the file (no download)."""
    rel = srcpath[len(mount) + 1:]
    fileid = fileid_for(rel)
    if fileid:
        raw = fetch_preview(fileid, size)
        if raw and write_preview(raw, outfile, srcpath, size):
            return 0
    return write_cloud_icon(outfile, size)  # transient failure → cloud icon, retried next view


def delegate(infile, outfile, size):
    """Defensive: a local file reached us (tumbler.rc routes these to the built-ins normally)."""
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
    mount = os.path.realpath(env("NC_MOUNT"))
    real = os.path.realpath(infile)
    if real == mount or real.startswith(mount + os.sep):
        return from_server(real, mount, outfile, size)
    return delegate(infile, outfile, size)


if __name__ == "__main__":
    sys.exit(main())
