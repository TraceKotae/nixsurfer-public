# modules/boot-orchestrator.nix — nixsurfer's login sequence (ADR-0029): NixMain's orchestrator
# contract (zaneyos docs/adr/0001-boot-orchestrator.md) over this machine's own steps — the
# credential store's unlock, the consented update, the vault entries, the trash reap.
#
# The program is ./boot-orchestrator.py; this file packages it and opens it, fullscreen, at every
# Plasma login. It holds no domain logic, and nothing here names a step: each step is a program on
# the session PATH, from the module that owns it (credential-store.nix, update-engine.nix,
# obsidian-vault.nix), and STEPS in the .py is the whole sequence.
{ pkgs, ... }:
let
  bootOrchestrator = pkgs.writers.writePython3Bin "boot-orchestrator" {
    libraries = [ pkgs.python3Packages.rich ];
    flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];
  } (builtins.readFile ./boot-orchestrator.py);

  # Wait for the Plasma session to finish its login transition — a window opened earlier can come up
  # before the desktop is ready — then open the fullscreen terminal. kitty, because it opens
  # fullscreen with focus and CLOSES when the orchestrator exits, which the desktop's default
  # terminal did not do cleanly. Title and padding are NixMain's boot window's (boot-start).
  loginLauncher = pkgs.writeShellScript "boot-orchestrator-login" ''
    sleep 3
    exec ${pkgs.kitty}/bin/kitty --start-as=fullscreen --title "Boot Orchestrator" \
      --override window_padding_width=20 ${bootOrchestrator}/bin/boot-orchestrator
  '';
in
{
  environment.systemPackages = [ bootOrchestrator pkgs.kitty ];

  # Built by a flake check: flake8 runs at build time, so a broken orchestrator fails the PR gate
  # instead of the next login.
  system.build.bootOrchestrator = bootOrchestrator;

  # At EVERY Plasma login, per user. KDE only honours autostart entries whose OnlyShowIn names KDE —
  # a GNOME value here would SILENTLY skip the whole sequence, the update with it. (XDG_CURRENT_DESKTOP
  # is KDE in a Plasma session, GDM as the display manager notwithstanding — ADR-0014.)
  environment.etc."xdg/autostart/boot-orchestrator.desktop".text = ''
    [Desktop Entry]
    Type=Application
    Name=Boot Orchestrator
    Comment=nixsurfer's login sequence: unlock, update, vault entries, trash reap (ADR-0029)
    Exec=${loginLauncher}
    Terminal=false
    OnlyShowIn=KDE;
    NoDisplay=true
  '';
}
