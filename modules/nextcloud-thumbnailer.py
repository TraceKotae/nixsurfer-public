"""nixsurfer Nextcloud thumbnailer — prevents on-demand downloads when GNOME thumbnails a file
on the rclone mount.

GNOME runs thumbnailers in a bubblewrap sandbox: no network, and the input file is bind-mounted to
a throwaway /tmp path, so we can't tell from the PATH whether the original is on the mount. But
statfs() on that bind-mounted path still reports the *backing* filesystem — FUSE (0x65735546) for
our rclone mount, btrfs/ext4 for local files. So:

  • FUSE (or undeterminable)  → write a small "loading" placeholder WITHOUT reading the file
    (no download); the nixsurfer-nc-thumbs service later swaps in the real Nextcloud preview.
  • local                     → delegate to the stock thumbnailer (reading a local file is fine).

Invoked by GNOME as:  nixsurfer-nc-thumbnailer %i %o %s
Baked env (nix wrapper): NC_PLACEHOLDER_DIR, NC_GDKPIXBUF, NC_FFMPEGTHUMB.
"""
import ctypes
import os
import shutil
import subprocess
import sys

FUSE_SUPER_MAGIC = 0x65735546
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".mpg", ".mpeg", ".wmv", ".3gp", ".flv"}


def fs_magic(path):
    """statfs f_type of the path's filesystem (metadata only, no content read), or None on error."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        buf = ctypes.create_string_buffer(128)  # struct statfs is 120 bytes on x86_64
        if libc.statfs(os.fsencode(path), buf) != 0:
            return None
        return int.from_bytes(buf.raw[:8], sys.byteorder)  # f_type = leading __fsword_t (8 bytes)
    except (OSError, AttributeError, ValueError):
        return None


def placeholder_for(size):
    """Largest baked placeholder <= the requested size (a thumbnail must not exceed its size-dir)."""
    pdir = os.environ["NC_PLACEHOLDER_DIR"]
    sizes = sorted(int(n[:-4]) for n in os.listdir(pdir) if n.endswith(".png") and n[:-4].isdigit())
    pick = sizes[0]
    for s in sizes:
        if s <= size:
            pick = s
    return os.path.join(pdir, f"{pick}.png")


def delegate(infile, outfile, size):
    """Local file → real thumbnail via the stock thumbnailer."""
    if os.path.splitext(infile)[1].lower() in VIDEO_EXT:
        cmd = [os.environ["NC_FFMPEGTHUMB"], "-i", infile, "-o", outfile, "-s", str(size)]
    else:
        cmd = [os.environ["NC_GDKPIXBUF"], "-s", str(size), infile, outfile]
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
    if fs_magic(infile) in (FUSE_SUPER_MAGIC, None):
        shutil.copyfile(placeholder_for(size), outfile)  # mount file: placeholder, never read it
        return 0
    return delegate(infile, outfile, size)


if __name__ == "__main__":
    sys.exit(main())
