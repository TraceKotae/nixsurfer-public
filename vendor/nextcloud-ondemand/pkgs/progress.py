"""nc-ondemand-progress — a progress dialog for large transfers on an on-demand Nextcloud mount.

A Wayland desktop has no hook to show progress when an app opens an un-cached file on the rclone
mount: the file manager just spins. This polls rclone's --rc `core/stats` and drives a
`zenity --progress` window for a transfer that is really moving a lot of data, closing it when the
transfer ends.

Two things decide whether a transfer is shown:

  * the file is at least --threshold-mb big, AND at least --min-moved-mb of it have moved. The
    second half matters: a program that only peeks at the start of a big file (a file manager
    working out the file type) is a transfer of a big file too, and used to pop this dialog for a
    file nobody opened.
  * the direction is named. rclone lists uploads and downloads in the same place; an upload carries
    a `dstFs`, a download does not. Copying a file INTO the mount is shown as "Uploading".

One watcher runs per account (each rclone mount has its own --rc port); --title tells the dialogs
apart. Runs as a user service in the graphical session (zenity needs the display). Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

MB = 1024 * 1024


def rc_stats(addr: str) -> dict:
    """POST to rclone's remote-control core/stats (no auth — bound to localhost)."""
    req = urllib.request.Request(f"http://{addr}/core/stats", data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=4) as resp:
        return json.load(resp)


def human(num: float) -> str:
    """Bytes -> short human string (e.g. 1.4GB)."""
    size = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f}B" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024
    return f"{size:.1f}GB"


def pick(stats: dict, threshold: int, min_moved: int) -> dict | None:
    """The largest active transfer worth a dialog, or None."""
    best = None
    for item in stats.get("transferring", []) or []:
        size = item.get("size", 0) or 0
        moved = item.get("bytes", 0) or 0
        if size >= threshold and moved >= min_moved and item.get("name"):
            if best is None or size > (best.get("size", 0) or 0):
                best = item
    return best


def caption(item: dict) -> tuple[int, str]:
    """(percent, text) for one transfer."""
    name = item["name"].rsplit("/", 1)[-1]
    size = item.get("size", 0) or 0
    moved = item.get("bytes", 0) or 0
    percent = max(0, min(100, int(moved * 100 / size))) if size else 0
    verb = "Uploading" if item.get("dstFs") else "Downloading"
    return percent, f"{verb} {name}  ({human(moved)} / {human(size)})"


class Dialog:
    """A single zenity --progress window we feed percentages and a caption. Crash-proof:
    if zenity can't start (no display, missing binary) it degrades to a silent no-op."""

    def __init__(self, title: str) -> None:
        try:
            self.proc = subprocess.Popen(
                ["zenity", "--progress", "--title", title, "--text", "Transferring…",
                 "--percentage", "0", "--auto-close", "--no-cancel", "--width", "400"],
                stdin=subprocess.PIPE, text=True)
        except OSError:
            self.proc = None

    def update(self, percent: int, text: str) -> None:
        if self.proc is None or self.proc.stdin is None:
            return
        try:
            self.proc.stdin.write(f"# {text}\n{percent}\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError):
            pass

    def close(self) -> None:
        if self.proc is None:
            return
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.write("100\n")
                self.proc.stdin.close()
        except (BrokenPipeError, ValueError):
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.terminate()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rc-addr", default="127.0.0.1:5572")
    parser.add_argument("--threshold-mb", type=int, default=16, help="smallest file worth a dialog")
    parser.add_argument("--min-moved-mb", type=int, default=4, help="bytes that must have moved before it shows")
    parser.add_argument("--interval", type=float, default=0.5)
    parser.add_argument("--title", default="Nextcloud")
    args = parser.parse_args()

    dialog = None
    current = None
    while True:
        try:
            stats = rc_stats(args.rc_addr)
        except (urllib.error.URLError, OSError, json.JSONDecodeError):
            # mount/rc not up yet, or a transient blip — drop any dialog and wait.
            if dialog is not None:
                dialog.close()
                dialog = None
                current = None
            time.sleep(2)
            continue

        item = pick(stats, args.threshold_mb * MB, args.min_moved_mb * MB)
        if item is None:
            if dialog is not None:
                dialog.close()
                dialog = None
                current = None
        else:
            if dialog is None or current != item["name"]:
                if dialog is not None:
                    dialog.close()
                dialog = Dialog(args.title)
                current = item["name"]
            dialog.update(*caption(item))
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
