"""nixsurfer Nextcloud thumbnailer — the no-download engine behind the file manager's thumbnails.

Execed by our KIO::ThumbnailCreator plugin (kio-nextcloud-thumbnail/, ADR-0014) with the freedesktop
`%i %o %s` argv. KIO runs that plugin in its `thumbnail` worker UN-sandboxed (unlike GNOME's bwrap'd
thumbnailers), so this script gets the file's REAL path and has network access. (Earlier it was
driven the same way by libfm-qt/PCManFM-Qt — ADR-0013 — and before that Tumbler; the script is
deliberately DE-independent.) One small script does it all, no placeholder/populator:

  • file under the mount → ask Nextcloud for its server-rendered preview (by fileId, a few KB) and
    write THAT, never reading the file itself (no download). A thumbnail costs a preview, never a
    file download. On failure we write nothing and exit non-zero; /etc/xdg/dolphinrc enables ONLY this
    plugin for the mount's image/video types (the file-reading built-ins are disabled), so there is NO
    fallback that would download — the file just shows a generic icon (one brief retry rides out a
    transient blip).
  • local / off-mount file → delegate to the stock thumbnailer (gdk-pixbuf / ffmpegthumbnailer).

Invoked as:  nixsurfer-nc-thumbnailer %i %o %s
Baked env (nix wrapper): NC_MOUNT, NC_SERVER, NC_USER, NC_PASSWORD_FILE, NC_GDKPIXBUF, NC_FFMPEGTHUMB.
"""
import base64
import io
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
    """Mount file → server preview, never reading the file (no download). On failure write nothing
    and exit non-zero: tumbler.rc excludes the built-ins from the mount, so there is no file-reading
    fallback to download — the file shows a generic icon. One brief retry rides out a transient blip."""
    rel = srcpath[len(mount) + 1:]
    for attempt in range(2):
        fileid = fileid_for(rel)
        if fileid:
            raw = fetch_preview(fileid, size)
            if raw and write_preview(raw, outfile, srcpath, size):
                return 0
        if attempt == 0:
            time.sleep(0.4)  # one short retry to ride out a transient network blip
    return 1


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
