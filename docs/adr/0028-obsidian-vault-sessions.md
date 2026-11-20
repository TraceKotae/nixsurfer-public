# 28. Obsidian vault sessions on nixsurfer — Nextcloud and git in tandem, as on NixMain

- Status: Accepted — decided by Daniel 2026-10-29, in manamesh's ad-hoc Obsidian-vault session;
  validated on the device the same evening (see Validation)
- Date: 2026-10-29
- Deciders: Daniel
- Amends: ADR-0010 (its premise that the disk holds no sensitive data), ADR-0022 §9 (KWallet now
  lives in the store; and the login does unlock it today), ADR-0002 (two programs are carried as
  copies of NixMain's)

## Context

On NixMain a vault is one pick in the launcher: it is synced, opened in Obsidian, and committed
when Obsidian closes (zaneyos ADR 0010). That rests on Nextcloud and git working in tandem: the
desktop client keeps the vaults' files — which the phone edits through Nextcloud — and each vault
has a `.git` of its own, which never syncs, that `nc-repo-sync` commits and pushes. Daniel asked
for the same here: *"replicate nixmains setup where nextcloud and git work in tandem"*. This
machine had only the on-demand mount (ADR-0026), no Obsidian, no sync client, no vault.

Measured on 2026-10-29: the eight vaults are about 3.7 GB of files and 3.6 GB of git, of which
`obsidian-private` is 6.7 GB; the disk had 75 GB free. Every vault is on gitlab.manamesh.org,
which glab's credential helper already serves here, as on NixMain. KWallet holds Brave's cookie
key, and the screen locker's PAM step opens it (`ksecretd --pam-login`) — ADR-0022 §9's "this
machine's login does not even unlock it" no longer holds.

A second machine committing the same vaults is a new case for the sync: Nextcloud brings each
machine's files to the other before git brings its commits. Fired in a scratch repo, a note
committed on one machine and delivered to the other made `nc-repo-sync` fail. NixMain's copy
learned that first (zaneyos ADR 0005, second amendment): what origin already has is taken in
before anything counts as a local change.

## Decision

Daniel's calls, 2026-10-29: *"perhaps just installing the regular sync client and just syncing
individual repos with it might be the easiest. We can then use the same guards as nixmain"*; then,
asked: KWallet **into the store**, **one folder per vault**, the vaults on the **plain disk, like
NixMain**, and **a copy in nixsurfer** of NixMain's two programs.

1. **The regular desktop client, one sync folder per vault.** `/repositories/<bucket>/<vault>` on
   the server syncs to the same path under `~/Nextcloud-Manamesh-Daniel` — NixMain's layout, which
   is the server's own. Each folder is added in the client's window once; a new vault is one more.
   `.git/` is in the client's declared exclude list, so a vault's git never syncs.
2. **The client starts with the store.** Its login lives in KWallet, and KWallet in the store
   (`~/.local/share/kwalletd`, bound like `~/.ssh`), so `nixsurfer-unlock` starts it, as it starts
   the mount; at a keyless login it is skipped. Its own autostart entry, which it writes at its
   first run, is owned here and hidden, as on NixMain.
3. **KWallet's daemons are restarted after a fresh open.** They start at login and read the empty
   plain-disk folder, so `nixsurfer-unlock` stops them — only processes that are KWallet's — and
   wakes fresh ones over D-Bus, which read the wallet in the store; it then asks KWallet whether it
   lists the wallet, and says so if not. NixMain's keyring dance, for KWallet; unmeasured until the
   first open after this lands. Whether the wallet keeps a password of its own once the store
   protects it is Daniel's open call.
4. **Each vault gets its `.git` from the origin its marker names** (`nc-repo-sync --attach`): the
   files stay as Nextcloud brought them, HEAD goes to origin, and what is here and not in origin
   shows as changes. It waits for the client to be idle — a folder still arriving would read as
   deletions — and runs after every open of the store and before every sync.
5. **The sessions are NixMain's:** `obsidian-vault` writes a launcher entry per vault, a pick runs
   `vault-sync` — the store if it is closed, the attach, `nc-repo-sync` for that vault, the entries
   — then opens it in `obsidian-session.service`, whose `ExecStopPost` lists the vault's own
   changes and asks: y, Enter or 10 s commits and pushes, n discards. Plain Obsidian and
   `obsidian://` links go through the session.
6. **`nc-repo-sync.py` and `obsidian-vault.py` are copies of NixMain's.** Both machines commit the
   same vault repos under the same rules, so **a fix made in one copy may be needed in the other
   — change both, never one.** Each file says so at its top, with the `diff` that compares them;
   they differ only in their machine block (the tree, the sync steps) and in the comments naming
   each machine's tools.

## Consequences

- A vault opens with one pick here too, and its edits are in git when Obsidian closes, unless n.
- **The plain disk now holds the vaults** — private notes among them. ADR-0010's "there is no
  sensitive data at rest" no longer holds; keeping them outside the store is Daniel's call.
- **Brave started before the touch cannot read its cookie key**, as on NixMain (zaneyos ADR-0006).
  At a keyless login the wallet is not there at all.
- **The first move of the wallet into the store is by hand, before this generation is switched
  to:** with the store open, and Brave and anything else using the wallet closed, its files go into
  `/var/lib/nixsurfer-store/kwalletd` (daniel, 0700) and the plain folder is left empty, root's,
  0755 and immutable — otherwise the next `nixsurfer-unlock` refuses (a mountpoint that is not
  empty), and a switch with the store open finds no directory to bind. Then a fresh login.
- The client's journal and log sit at each vault's root; `nc-repo-sync` keeps them out of git.
- The first attach of `obsidian-private` fetches about 3.3 GB, in the background after an unlock.
- Two machines commit the vaults: a note changed on both in different places is merged; the same
  lines changed on both go to a conflict branch for a hand, each machine keeping its own version.

## Alternatives considered

- **`nextcloudcmd` instead of the desktop client:** the same sync engine, run as a command, with
  the password from the store and no wallet. Daniel chose the regular client and NixMain's guards.
- **The vaults in an encrypted image opened by the same touch:** rejected — the plain disk, like
  NixMain.
- **One shared source for both machines, vendored like nextcloud-ondemand (ADR-0026):** rejected —
  a copy, with the warning in both.
- **One sync folder on `repositories/` with the code repos unticked:** new vaults would arrive by
  themselves, but so would every new small code repo.
- **Obsidian on the on-demand mount:** no git there, and no change notices through rclone.

## File map

- `modules/obsidian-vault.nix` — the client, the tree, the attach, the session, `vault-sync`, the
  Obsidian entry; `modules/obsidian-vault.py` and `modules/nc-repo-sync.py` — the copies.
- `modules/credential-store.nix` — the KWallet bind and `nixsurfer.credentialStore.userUnits`;
  `modules/nixsurfer-unlock.py` — the restart of KWallet's daemons after a fresh open.
- NixMain: zaneyos `modules/home/obsidian-vault.{nix,py}`, `modules/home/nc-repo-sync.py`, ADR 0010
  and ADR 0005's second amendment.

## Revision (2026-10-29, evening): one connection, the account's root to `~/NCRepoSync`

Set up on the device, the client got one connection — the account's root to `~/NCRepoSync`, what it
brings chosen in its window — not a folder per vault (decision 1). Daniel, asked whether to keep it:
*"yes lets keep it"*, and whether the root is the right start: *"root is fine"*. So:

- **The tree is `~/NCRepoSync/repositories`** — the server's paths below it, as on NixMain, whose
  connection is the account's root too.
- **A new vault needs nothing by hand.** A new folder on the server arrives by itself unless it is
  unticked (the client asks first only above 500 MB); the attach and the entry follow at the next
  unlock or pick. Code repos under a ticked folder arrive as plain files — no marker names an origin
  for them, so nothing attaches them.
- **The client's journal and log sit at `~/NCRepoSync`, above every repo**, as on NixMain (measured);
  `nc-repo-sync` still keeps them out of git wherever they are.
- **A logout does not close the store**, so only the first unlock after a boot restarts KWallet's
  daemons (decision 3); at a relogin they start afresh and read the store directly (measured: the
  wallet listed, and Brave, the client and KWallet Manager holding it).

## Revision (2026-10-29, late): the execute bit, and Obsidian's layout

- **The execute bit is not read from the files** (`core.fileMode false` in every vault): Nextcloud
  carries no permissions, so an executable it brought here would have been committed as plain —
  on both machines (Daniel: *"needed on nixmain and nixsurfer both"*).
- **Obsidian's `workspace.json` is no longer committed** (Daniel: *"yes ignore it"*): each machine
  writes its own layout there. A file origin stops tracking and ignores stays where it is when
  the sync takes the change in, instead of being deleted here and so, through Nextcloud,
  everywhere. Both in zaneyos ADR 0005 (items 7 and 8); the copy of `nc-repo-sync.py` takes them.

## Validation (2026-10-29, measured on the device)

- **The tandem:** the first attach gave six vaults their `.git` at the commits NixMain had pushed,
  with no changes — the files Nextcloud brought equal GitLab's, LFS files included. A session here
  committed and pushed (`dabaad9` in research-de); NixMain counted the files Nextcloud brought it as
  origin's ("3 already here"), moved to that commit, and committed nothing twice.
- **KWallet in the store, after a reboot:** at login `pam_kwallet5` could not write its salt into
  the empty, immutable plain folder ("Operation not permitted") — nothing reached the plain disk;
  after the touch the daemons ran fresh (`ksecretd` without the `--pam-login` PAM starts it with),
  KWallet listed the wallet, and the desktop client read its login from it with no password asked
  and connected.
- **What it took on the way:** this machine had no git identity (#90); the git template's LFS
  hook made each attach report failure after it had succeeded (#89); the client's folder was one
  connection at the account's root, not a folder per vault (#88).

## Revision (2026-11-04): Obsidian's code cache goes when its build changes

On NixMain every vault session of 2026-11-04 opened a grey window: Electron 43.8.3 ran the scripts
43.7.11 had compiled into `~/.config/obsidian/Code Cache`, which V8 takes as its own because the
two are the same V8. The evidence is zaneyos ADR 0010's amendment of that date. This machine was
next (measured 2026-11-04): its 24 cached scripts date from its last session, 2026-10-29 22:08, on
a generation wrapping 43.7.11, and it has run 43.8.3 since 2026-11-03 — the same Obsidian store
path as NixMain. Daniel: *"yes add it - to both nixmain and nixsurfer"*.

- **The copy of `obsidian-vault.py` takes NixMain's `code-cache` command**, the same hunks, so the
  copies' `diff` is what it was.
- **`obsidian-session.service` runs it before Obsidian** (`ExecStartPre`), on the path its
  `ExecStart` runs. The cache goes when that path resolves to another store path than the one in
  `~/.local/state/obsidian-vault/code-cache-build`, or when none is recorded, so the first session
  after this lands clears the cache from 2026-10-29. A clear that fails refuses the start, with a
  notification and a `sessions.log` line.

## Revision (2026-11-20): a version origin had on the way is origin's too

The Daily vault went to a conflict branch here (`conflict/main-20261120-113216`). Its `.git` was
117 commits behind origin, and ObsidianAI had written one note three times: Nextcloud had brought
the first version, and origin had gone on to the third (both measured — the server held the first).
`absorb_origin` knew a file as origin's version, HEAD's, or neither, took the first version for a
change on both sides, and so took nothing in: the 132 files Nextcloud had delivered, every one of
them origin's, were committed as this machine's, and the merge stopped on the note (add/add).
Nothing in that commit was this machine's, so `main` went back to origin and the branch was
deleted. The fix is zaneyos ADR 0005's amendment of this date (Daniel: *"lets fix it"*):

- **The copy of `nc-repo-sync.py` changes with NixMain's**, the same hunks, so the copies' `diff`
  is what it was. A file that holds a version origin had on the way is written from origin's
  latest — in a path origin changed, and in one it ended as HEAD has it: the briefing pipeline
  queues a job in `recording-jobs/pending/` at 05:33 and moves it to `done/` at about 07:03, and a
  tree that synced in between leaves the queued file behind, which the next commit would have
  queued again. Only a version origin never had keeps the tree out; each file put back is logged
  by name. The cost: a version restored on purpose — from Nextcloud's history, to undo a bot's
  edit — is overwritten with origin's latest instead of stopping the run; it is still in git.
- **Fired in a scratch rig on this machine:** the copy run on a fake tree with a local origin, ten
  scenarios, 46 checks. The engine before failed the note, both deletion cases, the queued job and
  a full `--yes` run (a conflict branch, as on the device); this one passes all of them, and still
  keeps a change made here, a deliberate revert to a version from before HEAD, and a file origin
  now ignores. A range git cannot read takes nothing in (`fetched: false`).
