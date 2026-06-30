"""nextcloud-progress — a native progress dialog for large on-demand Nextcloud downloads.

A Wayland desktop (unlike Windows' placeholder hydration) has no hook to show progress when an app opens
an un-cached file on the rclone mount — the file manager just spins. This bridges that gap:
it polls rclone's --rc `core/stats` and, for any transfer at/above a size threshold, drives a
`zenity --progress` dialog (the familiar "Copying…" window), closing it when the file lands.
It only appears on a genuine first fetch of a big file; a cached re-open transfers nothing.

One watcher runs per account (each rclone mount has its own --rc port); --title distinguishes the
dialogs. Runs as a user service in the graphical session (zenity needs the display). Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request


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


def biggest_transfer(stats: dict, threshold: int) -> dict | None:
    """The largest active transfer at/above threshold bytes, if any."""
    best = None
    for item in stats.get("transferring", []) or []:
        size = item.get("size", 0) or 0
        if size >= threshold and item.get("name"):
            if best is None or size > (best.get("size", 0) or 0):
                best = item
    return best


class Dialog:
    """A single zenity --progress window we feed percentages and a caption. Crash-proof:
    if zenity can't start (no display, missing binary) it degrades to a silent no-op."""

    def __init__(self, title: str) -> None:
        try:
            self.proc = subprocess.Popen(
                ["zenity", "--progress", "--title", title, "--text", "Downloading…",
                 "--percentage", "0", "--auto-close", "--no-cancel", "--width", "400"],
                stdin=subprocess.PIPE, text=True)
        except OSError:
            self.proc = None

    def update(self, percent: int, caption: str) -> None:
        if self.proc is None or self.proc.stdin is None:
            return
        try:
            self.proc.stdin.write(f"# {caption}\n{percent}\n")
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
    parser.add_argument("--threshold-mb", type=int, default=16)
    parser.add_argument("--interval", type=float, default=0.5)
    parser.add_argument("--title", default="Nextcloud")
    args = parser.parse_args()
    threshold = args.threshold_mb * 1024 * 1024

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

        item = biggest_transfer(stats, threshold)
        if item is None:
            if dialog is not None:
                dialog.close()
                dialog = None
                current = None
        else:
            name = item["name"].rsplit("/", 1)[-1]
            size = item.get("size", 0) or 0
            done = item.get("bytes", 0) or 0
            percent = max(0, min(100, int(done * 100 / size))) if size else 0
            if dialog is None or current != item["name"]:
                if dialog is not None:
                    dialog.close()
                dialog = Dialog(args.title)
                current = item["name"]
            dialog.update(percent, f"Downloading {name}  ({human(done)} / {human(size)})")
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
