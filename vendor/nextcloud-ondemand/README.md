# nextcloud-ondemand

Mounts Nextcloud accounts on demand with `rclone mount` and lets Dolphin browse them, with
thumbnails, without downloading the files. A NixOS module, a small KIO thumbnail plugin, and a
self-test.

A file is fetched when you open it. Thumbnails come from the server's rendered previews. Opening a
folder downloads nothing; [docs/adr/0001](docs/adr/0001-browsing-downloads-nothing.md) says what
that takes and what was measured.

## Use

This repo is private, and a machine's config repo cannot fetch it while building: the laptops'
update engines, their CI and the estate's builder each hold a credential for one repository. So each
config repo carries a copy, pinned to a commit here:

```
vendor/nextcloud-ondemand/       the tree of this repo at that commit; never edited there
vendor/nextcloud-ondemand.nix    the commit and the hash of that directory
```

```nix
# in the system's modules
imports = [ "${import ./vendor/nextcloud-ondemand.nix}/module.nix" ];

services.nextcloudOndemand = {
  enable = true;
  user = "alice";
  serverUrl = "https://cloud.example.org";
  accounts.Nextcloud = {
    username = "alice";                          # the Nextcloud user ID
    # loginName = "alice@example.org";           # only when the app password was minted under another login
    passwordFile = "/etc/secrets/nextcloud-app-pw";   # an app password, mode 600, owned by alice
    mountPath = "/home/alice/Nextcloud";
  };
};
```

Every option is described in [module.nix](module.nix). Log out and in once after the first switch:
the plugin path, the MIME override and the slow-path list belong to the session.

### Changing something

Change it here, then bring each machine's copy up to date. Inside the config repo, on a station that
can read this repo:

```
vendor/nextcloud-ondemand/update-vendored     # replaces the copy with this repo's main, re-pins, stages
git diff --cached --stat                      # review, commit, open the PR
```

The first time, run it from a checkout of this repo instead. `vendor/nextcloud-ondemand.nix` holds the
hash of the directory as it was pulled; a config repo whose copy was edited in place stops evaluating.

On a desktop that is not Plasma, put `config.services.nextcloudOndemand.kioPlugin` on
`QT_PLUGIN_PATH` yourself. To write the plugin allowlist into a user's own `dolphinrc` instead of
`/etc/xdg`, turn `thumbnails.allowlist.dolphinrc` off and use `previewPlugins`.

## What runs

| | |
|---|---|
| `nextcloud-mount-<account>` | user service: the rclone mount |
| `nextcloud-progress-<account>` | user service: a progress dialog once a transfer of a big file has moved 4 MB, labelled Downloading or Uploading |
| `ncondemandthumbnail` | KIO plugin: asks the server for a preview, never opens the file |
| `nextcloud-reap-trash` | purges the `.Trash-<uid>` folders desktops drop at a mount's root (to Nextcloud's own Deleted files) |

## Is it working?

```
$ nc-ondemand-selftest
ok       -           png by name  picture.png is image/png, decided by-name
ok       -           plugin       installed; Dolphin may use directorythumbnail,ncondemandthumbnail (locked)
ok       Nextcloud   mounted      fuse.rclone at /home/alice/Nextcloud
ok       Nextcloud   read cost    buffer-size 0, first chunk 262144 bytes
ok       Nextcloud   slow path    KDE sees NFS
ok       Nextcloud   preview      290 ms for Photos/2026/IMG_0001.jpg

PASS: 6 of 6 checks ok
```

Run it inside the desktop session. Each line is asked of the running piece itself; a question that
could not be asked says `UNREAD` and fails the run.

`nc-ondemand-selftest --touched 10` lists what the mounts pulled into their cache in the last ten
minutes. Browse some folders in Dolphin, then run it: it should list only files you opened.

Run both after a KDE or Qt update. A regression here is silent: thumbnails keep appearing, they just
start costing downloads.

## Limits

- Folders on a mount show plain folder icons, not previews of their contents.
- A file in the folder on screen whose name does not name one type (`.exe`, `.iso`, `.opus`, later
  parts of a split archive, no extension) still gets one small read, about a quarter of a megabyte.
- Programs other than KDE's read what they read; they only benefit from reads being cheap.
- The server decides what has a preview. Animated WebP, PDF and office files have none here and
  show generic icons.

## Developing

`nix flake check` compiles the plugin, runs the helper against a fake server (every exit once),
holds the progress watcher to its rules and evaluates the module for two accounts. A config repo
builds the first two again in its own CI, from its copy and against its own nixpkgs:
`(import "${import ./vendor/nextcloud-ondemand.nix}/pkgs" { inherit pkgs; })` has
`kioPluginCompileTest` and `scriptTests`.
