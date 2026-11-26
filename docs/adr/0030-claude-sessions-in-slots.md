# 30. Claude sessions in slots — NixMain's slots, the same file

- Status: Accepted — decided by Daniel 2026-11-26; not yet run on the device
- Date: 2026-11-26
- Deciders: Daniel
- Amends: ADR-0002 (one more program is NixMain's), ADR-0028 (a program shared with NixMain can be
  the same file, not only a copy with a machine block)

## Context

On NixMain, `slots manamesh` opens one kitty window with a tab per checkout of manamesh, and each tab
keeps a Claude session in its checkout
(zaneyos ADR 0018). Before each fresh session the tab fetches and puts the checkout on main, but only
when nothing would be lost; a checkout holding work gets a session whose first turn reports that work
and waits. A tab brings back the conversation it was running unless that ended with a clean exit, so
a reboot, a power cut or a closed window costs no conversation (its amendment of 2026-11-22). Daniel,
2026-11-26: *"I would like to port it to nixsurfer."*

Measured on this machine the same day: kitty is installed (the login window and the vault commit
windows run in it). The checkouts are already laid out as
NixMain's, `~/Projects/repos/{forge,gitlab,github}`, five of them manamesh's. forge.manamesh.org is a
mesh address, and git's credential helper for it is glab's, whose token is in the store (ADR-0022):
with the store closed, nothing reaches the forge. NixMain's slots.py held two things of its own, its
roots as a default and a lookup of Hyprland's windows; it was changed to hold neither (zaneyos ADR
0018, amendment of 2026-11-26). Both repos are private, so this one cannot take the file from zaneyos
while it builds.

## Decision

Daniel's calls, 2026-11-26 (*"1 yes, 2. yes as recommended, 3. a, 4. as recommended"*):

1. **The same file as NixMain's.** `modules/slots.py` is zaneyos `modules/home/cli/slots.py` byte for
   byte, not a copy with a machine block as nc-repo-sync.py and obsidian-vault.py are (ADR-0028). A fix
   made in either repo goes into the other as the whole file, and `cmp` of the two prints nothing. What
   is this machine's own is in `modules/slots.nix`.
2. **The roots are `~/Projects/repos/{forge,gitlab,github}`**: the checkouts this machine already had,
   under NixMain's names, so `slots gitlab/NAME` reads the same on both. Daniel took a recommendation of
   a new `~/repos/…` with three fresh manamesh clones, made on a probe that stopped one folder short of
   this layout; it was corrected before anything was cloned.
3. **`slots NAME` opens the credential store first** when it is closed: `nixsurfer-unlock`, one touch.
   With no key, or the touch refused, no window opens and the unlock's exit is passed on, as a vault
   pick does (`vault-sync`, ADR-0028). `--status`, `--help`, and what the tabs and hooks run need no
   forge and pass straight through.
4. **The rest is NixMain's:** a tab per checkout running `claude --remote-control --effort max`,
   unnamed, the checkout put on main only when nothing would be lost, the conversation back unless it
   ended cleanly, the records and the log in `~/.local/state/slots`. A flake check builds slots, so a
   slots.py that fails flake8, or a gate that fails shellcheck, fails the PR.

## Consequences

- A change to slots is the same file committed in both repos; each says so at its top.
- `slots manamesh` opens a tab for every manamesh checkout here, one Claude session each: five on
  2026-11-26. A session took 280–430 MB on NixMain (measured); this machine had 6 GB free.
- The waiting screen and `--status` name no window for a session started by hand: that is Hyprland's
  to say, and this desktop is Plasma.
- Records, the log and the locks are this machine's own: a conversation a tab ran on NixMain does not
  come back here, nor the other way round.
- A checkout Claude has not run in here asks its trust question once, in its tab.
