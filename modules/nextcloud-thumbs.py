"""nixsurfer Nextcloud thumbnail populator.

The thumbnailer leaves a "loading" placeholder in the freedesktop thumbnail cache for files on the
rclone mount (no download). This service watches that cache and, for each placeholder belonging to a
mounted file, fetches Nextcloud's server-rendered preview (by fileId) and overwrites the placeholder
with the real thumbnail — so a thumbnail costs a few-KB preview, never a file download. The real
thumbnail appears on the folder's next redraw/revisit.

We tag what we write with an X-NC-Populated tEXt marker so our own writes aren't reprocessed, and we
ignore cache entries whose Thumb::URI isn't under the mount (local files thumbnailed in place).

Deps: Pillow; inotifywait (inotify-tools) on PATH; stdlib urllib for HTTP.
"""
import argparse
import base64
import io
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, PngImagePlugin

NS = {"d": "DAV:", "oc": "http://owncloud.org/ns"}
SIZE_DIRS = {"normal": 128, "large": 256, "x-large": 512, "xx-large": 1024}
MARKER = "X-NC-Populated"
PROPFIND_BODY = (
    '<?xml version="1.0"?>'
    '<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">'
    '<d:prop><oc:fileid/></d:prop></d:propfind>'
).encode()


def png_text(path):
    """{keyword: value} of a PNG's tEXt chunks, read directly (no image decode), or {} on error."""
    out = {}
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return out
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return out
    i = 8
    while i + 8 <= len(data):
        ln = int.from_bytes(data[i:i+4], "big")
        typ = data[i+4:i+8]
        if typ == b"tEXt":
            k, _, v = data[i+8:i+8+ln].partition(b"\x00")
            out[k.decode("latin-1")] = v.decode("latin-1")
        if typ == b"IEND":
            break
        i += 12 + ln
    return out


class Populator:
    def __init__(self, args):
        self.server = args.server.rstrip("/")
        self.user = args.user
        pw = open(args.password_file, encoding="utf-8").read().strip()
        self.auth = "Basic " + base64.b64encode(f"{self.user}:{pw}".encode()).decode()
        self.dav_base = f"{self.server}/remote.php/dav/files/{self.user}"
        self.mount = os.path.realpath(args.mount)  # /home/<user>/Nextcloud
        self.dir_cache = {}                        # reldir -> (expiry, {name: fileid})
        self.dir_lock = threading.Lock()

    def _open(self, method, url, body=None, headers=None):
        hdr = {"Authorization": self.auth}
        if headers:
            hdr.update(headers)
        req = urllib.request.Request(url, data=body, method=method, headers=hdr)
        return urllib.request.urlopen(req, timeout=20)

    def fileid_for(self, relpath):
        """fileId of an account-relative path, via a TTL-cached per-directory PROPFIND."""
        reldir, name = os.path.split(relpath)
        now = time.monotonic()
        with self.dir_lock:
            hit = self.dir_cache.get(reldir)
            if hit and hit[0] > now:
                return hit[1].get(name)
        quoted = "/".join(urllib.parse.quote(p) for p in reldir.split("/")) if reldir else ""
        url = f"{self.dav_base}/{quoted}".rstrip("/") + "/"
        try:
            with self._open("PROPFIND", url, PROPFIND_BODY,
                            {"Depth": "1", "Content-Type": "application/xml"}) as resp:
                xml = resp.read()
        except (urllib.error.URLError, OSError):
            return None
        mapping = {}
        try:
            for r in ET.fromstring(xml).findall("d:response", NS):
                href = r.find("d:href", NS)
                fid = r.find(".//oc:fileid", NS)
                if href is not None and fid is not None and fid.text:
                    fname = urllib.parse.unquote(href.text.rstrip("/").split("/")[-1])
                    mapping[fname] = fid.text
        except ET.ParseError:
            return None
        with self.dir_lock:
            self.dir_cache[reldir] = (now + 300, mapping)
        return mapping.get(name)

    def fetch_preview(self, fileid, size):
        url = f"{self.server}/index.php/core/preview?fileId={fileid}&x={size}&y={size}&a=1"
        try:
            with self._open("GET", url) as resp:
                return resp.read() if resp.status == 200 else None
        except (urllib.error.URLError, OSError):
            return None

    def relpath_under_mount(self, uri):
        """Account-relative path if `uri` (a file:// URI) is under the mount, else None."""
        if not uri.startswith("file://"):
            return None
        path = urllib.parse.unquote(urllib.parse.urlparse(uri).path)
        if path.startswith(self.mount + "/"):
            return path[len(self.mount) + 1:]
        return None

    def process(self, cache_file):
        size = SIZE_DIRS.get(os.path.basename(os.path.dirname(cache_file)))
        if size is None:
            return
        text = png_text(cache_file)
        if MARKER in text:                 # our own real thumbnail → skip (no write loop)
            return
        rel = self.relpath_under_mount(text.get("Thumb::URI", ""))
        if rel is None:                    # local file / not on the mount → leave it
            return
        fileid = self.fileid_for(rel)
        if not fileid:
            return
        raw = self.fetch_preview(fileid, size)
        if raw:
            self.write_thumb(cache_file, raw, text.get("Thumb::URI", ""), text.get("Thumb::MTime", ""))

    def write_thumb(self, cache_file, raw, uri, mtime):
        try:
            im = Image.open(io.BytesIO(raw)).convert("RGB")
        except (OSError, SyntaxError):
            return
        meta = PngImagePlugin.PngInfo()
        meta.add_text("Thumb::URI", uri)
        if mtime:
            meta.add_text("Thumb::MTime", mtime)
        meta.add_text(MARKER, "1")
        tmp = cache_file + ".nctmp"
        try:
            im.save(tmp, "PNG", pnginfo=meta)
            os.chmod(tmp, 0o600)
            os.replace(tmp, cache_file)    # atomic
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def run(self, cache_root):
        dirs = [os.path.join(cache_root, d) for d in SIZE_DIRS]
        for d in dirs:
            os.makedirs(d, mode=0o700, exist_ok=True)
        cmd = ["inotifywait", "-m", "-q", "-e", "close_write", "-e", "moved_to",
               "--format", "%w%f", *dirs]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
        with ThreadPoolExecutor(max_workers=6) as pool:
            for line in proc.stdout:
                path = line.rstrip("\n")
                if path.endswith(".png"):
                    pool.submit(self._safe, path)

    def _safe(self, path):
        try:
            self.process(path)
        except Exception:  # noqa: BLE001 — a watcher must never die on one bad file
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--password-file", required=True)
    ap.add_argument("--mount", required=True)
    ap.add_argument("--cache", required=True)
    args = ap.parse_args()
    Populator(args).run(args.cache)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
