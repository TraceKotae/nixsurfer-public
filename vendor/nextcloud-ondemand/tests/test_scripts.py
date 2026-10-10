"""Takes every exit of the thumbnail helper once, against a fake server, and holds the progress
watcher to its two rules. Run by `nix flake check` (flake.nix: checks.scripts).

    THUMBNAILER=<the helper's binary> PROGRESS=<progress.py> python3 test_scripts.py
"""
import base64
import http.server
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

from PIL import Image

THUMBNAILER = os.environ["THUMBNAILER"]
PASSWORD = "app-pw-123"


def png(mode="RGBA", size=(600, 400)):
    buf = io.BytesIO()
    Image.new(mode, size, (10, 200, 30, 0) if mode == "RGBA" else (10, 200, 30)).save(buf, "PNG")
    return buf.getvalue()


class Server:
    """Answers each request with the next scripted (status, body, delay); remembers what it was asked."""

    def __init__(self):
        self.script, self.seen = [], []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.seen.append((self.path, self.headers.get("Authorization")))
                status, body, delay = outer.script.pop(0) if outer.script else (500, b"unscripted", 0)
                time.sleep(delay)
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass   # the helper gave up and hung up, which is the point of that case

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def expect(self, *answers):
        self.script, self.seen = list(answers), []


def run(table, infile, outfile, extra_env=None):
    env = dict(os.environ, NC_ACCOUNTS_FILE=table, NC_GDKPIXBUF="/nonexistent", NC_FFMPEGTHUMB="/nonexistent")
    env.update(extra_env or {})
    started = time.monotonic()
    done = subprocess.run([THUMBNAILER, infile, outfile, "256"], env=env, capture_output=True, text=True, timeout=30)
    return done.returncode, done.stderr, time.monotonic() - started


def check(name, condition, detail=""):
    if not condition:
        print(f"FAIL  {name}  {detail}")
        sys.exit(1)
    print(f"ok    {name}")


def test_thumbnailer(tmp):
    server = Server()
    mount = os.path.join(tmp, "mount")
    odd = os.path.join(mount, "Fotos & mehr", "Bär +1 #2.png")
    os.makedirs(os.path.dirname(odd))
    with open(odd, "wb") as fh:
        fh.write(b"never read")
    os.chmod(odd, 0)   # unreadable: a helper that opened the file would fail right here
    pwfile = os.path.join(tmp, "pw")
    with open(pwfile, "w") as fh:
        fh.write(PASSWORD + "\n")
    table = os.path.join(tmp, "accounts.json")
    with open(table, "w") as fh:
        json.dump([{"name": "a", "mount": mount, "server": server.url, "login": "me@example.org", "pwfile": pwfile, "rc": "x"}], fh)
    out = os.path.join(tmp, "out.png")

    # 200: one request, by path, with the login, and the file itself untouched
    server.expect((200, png(), 0))
    code, err, _ = run(table, odd, out)
    check("preview is written", code == 0 and err == "", err)
    with Image.open(out) as im:
        check("fits the asked size and keeps transparency", max(im.size) <= 256 and im.mode == "RGBA", f"{im.size} {im.mode}")
        check("names the source in the PNG", im.text.get("Thumb::URI", "").startswith("file://"))
    check("exactly one request", len(server.seen) == 1, str(server.seen))
    asked = urllib.parse.urlsplit(server.seen[0][0])
    query = urllib.parse.parse_qs(asked.query)
    check("asks core/preview.png", asked.path == "/index.php/core/preview.png", asked.path)
    check("by the file's path under the mount", query["file"] == ["/Fotos & mehr/Bär +1 #2.png"], str(query))
    check("at the size asked, aspect kept, no icon fallback", (query["x"], query["y"], query["a"], query["forceIcon"]) == (["256"], ["256"], ["1"], ["0"]), str(query))
    check("with the login, not a user id", server.seen[0][1] == "Basic " + base64.b64encode(f"me@example.org:{PASSWORD}".encode()).decode())

    # 404: said once, not retried, nothing written
    os.remove(out)
    server.expect((404, b"[]", 0))
    code, err, _ = run(table, odd, out)
    check("404 fails with its reason", code == 1 and "no preview (HTTP 404)" in err and odd in err, err)
    check("404 is not retried", len(server.seen) == 1, str(server.seen))
    check("404 writes nothing", not os.path.exists(out))

    # 500 then 200: the one retry
    server.expect((500, b"", 0), (200, png("RGB"), 0))
    code, err, _ = run(table, odd, out)
    check("a server error is retried once", code == 0 and len(server.seen) == 2, f"{code} {server.seen} {err}")

    # 500 twice: gives up after the retry
    server.expect((500, b"", 0), (500, b"", 0), (200, png(), 0))
    code, err, _ = run(table, odd, out)
    check("only once", code == 1 and len(server.seen) == 2 and "HTTP 500" in err, f"{code} {len(server.seen)} {err}")

    # 401: an auth problem is named and not retried
    server.expect((401, b"", 0))
    code, err, _ = run(table, odd, out)
    check("401 fails with its reason, once", code == 1 and "HTTP 401" in err and len(server.seen) == 1, err)

    # a body that is no image
    server.expect((200, b"<html>login</html>", 0))
    code, err, _ = run(table, odd, out)
    check("a non-image answer fails with its reason", code == 1 and "not an image" in err, err)

    # a server that never answers: out inside the deadline, well before KIO's 5 s
    server.expect((200, png(), 20))
    code, err, took = run(table, odd, out)
    check("a silent server is abandoned in time", code == 1 and took < 4.0, f"{took:.1f}s {err}")
    check("and says so", "gave up" in err or "timed out" in err, err)

    # the app password is missing
    with open(table, "w") as fh:
        json.dump([{"mount": mount, "server": server.url, "login": "me", "pwfile": os.path.join(tmp, "nope")}], fh)
    server.expect()
    code, err, _ = run(table, odd, out)
    check("a missing app password is named, and nothing is asked", code == 1 and "app password unreadable" in err and not server.seen, err)

    # an older table that says "user"
    with open(table, "w") as fh:
        json.dump([{"mount": mount, "server": server.url, "user": "olduser", "pwfile": pwfile}], fh)
    server.expect((200, png(), 0))
    code, err, _ = run(table, odd, out)
    check("an older table's user is the login", code == 0 and server.seen[0][1] == "Basic " + base64.b64encode(f"olduser:{PASSWORD}".encode()).decode(), err)

    # a file on no mount goes to the stock thumbnailers, by extension
    calls = os.path.join(tmp, "calls")
    stub = os.path.join(tmp, "stub")
    with open(stub, "w") as fh:
        fh.write(f'#!/bin/sh\necho "$0 $*" >> {calls}\nexit 0\n')
    os.chmod(stub, stat.S_IRWXU)
    gdk, ffmpeg = os.path.join(tmp, "gdk"), os.path.join(tmp, "ffmpeg")
    os.symlink(stub, gdk)
    os.symlink(stub, ffmpeg)
    local = os.path.join(tmp, "elsewhere")
    os.makedirs(local)
    server.expect()
    for name in ("a.jpg", "b.MKV"):
        code, err, _ = run(table, os.path.join(local, name), out, {"NC_GDKPIXBUF": gdk, "NC_FFMPEGTHUMB": ffmpeg})
        check(f"{name} off the mount is delegated", code == 0, err)
    with open(calls) as fh:
        lines = fh.read().splitlines()
    check("images to gdk-pixbuf, video to ffmpegthumbnailer",
          lines == [f"{gdk} -s 256 {local}/a.jpg {out}", f"{ffmpeg} -i {local}/b.MKV -o {out} -s 256"], str(lines))
    check("and the server is not asked", not server.seen)

    # a stock thumbnailer that hangs is cut off too
    with open(stub, "w") as fh:
        fh.write("#!/bin/sh\nexec sleep 20\n")   # exec: the stub itself must be what gets killed
    code, err, took = run(table, os.path.join(local, "a.jpg"), out, {"NC_GDKPIXBUF": gdk})
    check("a hanging stock thumbnailer is cut off in time", code == 1 and took < 4.0 and "took too long" in err, f"{took:.1f}s {err}")


def test_progress():
    spec = importlib.util.spec_from_file_location("progress", os.environ["PROGRESS"])
    progress = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(progress)
    mb = progress.MB

    def pick(*items):
        return progress.pick({"transferring": list(items)}, 16 * mb, 4 * mb)

    peek = {"name": "dir/big.7z.002", "size": 500 * mb, "bytes": 256 * 1024}
    download = {"name": "dir/film.mkv", "size": 900 * mb, "bytes": 40 * mb}
    upload = {"name": "dir/archive.zip", "size": 200 * mb, "bytes": 30 * mb, "dstFs": "remote:", "srcFs": "cache"}
    small = {"name": "dir/photo.jpg", "size": 5 * mb, "bytes": 5 * mb}

    check("a peek at a big file gets no dialog", pick(peek) is None)
    check("a small file gets no dialog", pick(small) is None)
    check("nothing moving gets no dialog", progress.pick({}, 16 * mb, 4 * mb) is None and progress.pick({"transferring": None}, 16 * mb, 4 * mb) is None)
    check("a real download gets one", pick(peek, download, small) is download)
    check("the largest wins", pick(upload, download) is download)
    check("a download is called a download", progress.caption(download) == (4, "Downloading film.mkv  (40.0MB / 900.0MB)"), str(progress.caption(download)))
    check("an upload is called an upload", progress.caption(upload) == (15, "Uploading archive.zip  (30.0MB / 200.0MB)"), str(progress.caption(upload)))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        test_thumbnailer(tmp)
    test_progress()
    print("all script tests passed")
