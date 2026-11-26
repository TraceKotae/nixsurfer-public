# modules/slots.nix — slots: a Claude session in every checkout of a repo, one kitty tab each, as on
# NixMain (ADR-0030; zaneyos ADR 0018). `slots NAME` opens one kitty window with a tab per checkout —
# NAME, NAME-2, NAME-3, … side by side in one of the roots below — and each tab keeps a Remote Control
# session at max effort in its checkout: the conversation it had, resumed, unless that ended with a
# clean exit (a reboot, a power cut or a closed window does not end it), else a fresh one on main at
# origin/main; in a checkout whose work is not shown to be on main, a session whose first turn looks at
# that work and waits for Daniel's word. How the loop decides, and its failure signals, is ./slots.py's
# header.
#
# slots.py is NixMain's file byte for byte (zaneyos modules/home/cli/slots.py), by Daniel's call
# (ADR-0030): a fix made in either repo goes into the other as the whole file, and the two never
# differ. What is this machine's own is here: the roots, and the credential store opened first.
#   cmp <zaneyos clone>/modules/home/cli/slots.py <this clone>/modules/slots.py
{ config, lib, pkgs, ... }:
let
  username = "daniel";
  # Where `slots NAME` looks for NAME, one folder deep: the checkouts this machine already had, under
  # NixMain's names, so `slots gitlab/NAME` reads the same on both.
  roots = map (r: "/home/${username}/Projects/repos/${r}") [ "forge" "gitlab" "github" ];
  storeMount = config.nixsurfer.credentialStore.mountPoint;

  # The loop: what each tab runs (SLOTS_SELF), and what each session's SessionStart hook calls.
  # claude and kitty come from the session's PATH on purpose, as on NixMain: each fresh session runs
  # the claude the system has now (Renovate moves its pin), and `kitty @` talks to the kitty that runs.
  loop =
    let
      py = pkgs.writers.writePython3Bin "slots" {
        libraries = [ pkgs.python3Packages.rich ];
        flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];
      } (builtins.readFile ./slots.py);
    in
    pkgs.symlinkJoin {
      name = "slots-loop";
      paths = [ py ];
      nativeBuildInputs = [ pkgs.makeWrapper ];
      postBuild = ''
        wrapProgram $out/bin/slots \
          --prefix PATH : ${lib.makeBinPath [ pkgs.git pkgs.libnotify ]} \
          --set SLOTS_ROOTS ${lib.escapeShellArg (lib.concatStringsSep ":" roots)} \
          --set SLOTS_SELF $out/bin/slots
      '';
    };

  # `slots NAME`: the credential store first. The forge is on the mesh, and git's token for it is
  # glab's (`glab auth git-credential`): both are in the store (credential-store.nix), so with it
  # closed no tab could fetch and no session could push. Closed, nixsurfer-unlock opens it (one
  # touch). When it stays closed its exit is passed on — 2 no key, 1 refused — and no window opens,
  # as vault-sync does for a vault pick (obsidian-vault.nix); 10 is open with a note on its screen,
  # and the window opens. --status, --help, and what the tabs and hooks run need no forge and pass
  # straight through.
  slots = pkgs.writeShellApplication {
    name = "slots";
    runtimeInputs = [ pkgs.util-linux ];
    text = ''
      if [ "$#" -eq 1 ] && [ "''${1#-}" = "$1" ] && ! mountpoint -q ${storeMount}; then
        rc=0
        nixsurfer-unlock || rc=$?
        if [ "$rc" -ne 0 ] && [ "$rc" -ne 10 ]; then
          echo "slots: the credential store stayed closed (nixsurfer-unlock: exit $rc; 2 no key, 1 refused), so no window opens: the forge and git's token for it are in the store. Once it is open: slots $1" >&2
          exit "$rc"
        fi
      fi
      exec ${loop}/bin/slots "$@"
    '';
  };
in
{
  environment.systemPackages = [ slots ];
  # Built by a flake check (flake.nix): a slots.py brought over that no longer passes flake8, or a
  # gate that fails shellcheck, fails the PR instead of the device.
  system.build.slots = slots;
}
