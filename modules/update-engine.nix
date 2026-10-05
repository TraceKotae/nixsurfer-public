# modules/update-engine.nix — the bespoke update engine (ADR-0003/0004/0007/0018).
#
# Two halves — their sources + packaging live in ./engine-package.nix so the self-bump
# (ADR-0018) can build them standalone via `nix build .#engine`, without a full
# nixosConfiguration eval:
#   • nixsurfer-update       — USER-facing Python/Rich orchestrator (modules/nixsurfer-update.py),
#                              autostarted at every Plasma login and runnable by hand. Owns the UX:
#                              a 10s boot-settle countdown, a network gate, what is waiting UPSTREAM
#                              of main (ADR-0025), the consent prompt, the post-consent engine
#                              self-bump (relaunches itself into a changed engine via --resume-apply),
#                              the pre-built question (`plan`: ask the builder and come back, or
#                              build here — ADR-0025), a live build view (progress bar +
#                              download/compile stats parsed from the internal-json feed on the
#                              wrapper's stdout), and a sleep-to-close (no blocking `read`).
#                              `-y` moves the consent from the prompt to the command line, for a run
#                              with no terminal (SSH, an agent); the login autostart never passes it.
#                              Style mirrors ~/zaneyos/modules/home/nc-repo-sync.py.
#   • nixsurfer-update-priv  — ROOT wrapper (sudo NOPASSWD), verbs check|prepare|plan|apply|reboot|reap,
#                              doing every privileged step: the git pull with the read-only deploy
#                              key, the engine self-bump staging (prepare) and hand-over (apply
#                              step-0), the dry-run that says what an install would cost (plan),
#                              the sleep-inhibited build/activate/rollback (a logind block
#                              lock keeps the tablet awake for the whole apply), and the fleet-logs
#                              ledger push. Signals the UI via EXIT CODES:
#                              0 = up to date / switched ok · 2 = kernel staged, reboot pending · 1 = fail.
#
# CRUX (ADR-0004) — evaluate EXACTLY ONCE: `apply` builds the toplevel, then activates
# that built ./result directly via `nix-env --set` + `switch-to-configuration` (the same two ops
# stock `nixos-rebuild switch` performs, verified against nixos-rebuild-ng 26.05), with no second eval.
{ config, lib, pkgs, ... }:

let
  cfg = config.nixsurfer.updateEngine;

  enginePkgs = import ./engine-package.nix;
  engine = enginePkgs.mkEngine {
    inherit pkgs;
    settings = {
      inherit (cfg) workDir configRepoUrl logsRepoUrl branch
        configKeyFile logsKeyFile strictHostKeyChecking builderPoke;
    };
  };
  inherit (engine) nixsurfer-update nixsurfer-update-priv;

  # What the login terminal runs: cfg.preLaunch first when one is set (the credential store's
  # unlock, ADR-0022 — the store has to open before anything asks for a token), then the
  # orchestrator. The pre-command's exit code never stops the update run, but a REFUSAL is said
  # out loud: a bare `|| true` would turn "refused to open over a dirty mountpoint" into silence.
  loginSession = pkgs.writeShellScript "nixsurfer-login-session" ''
    ${lib.optionalString (cfg.preLaunch != null) ''
      rc=0; ${cfg.preLaunch} || rc=$?
      if [ "$rc" = 1 ]; then
        printf '\n  ⚠ the pre-launch step REFUSED (exit 1) — read the panel above before continuing.\n\n'
      fi
    ''}
    exec ${nixsurfer-update}/bin/nixsurfer-update
  '';

  # Autostart launcher: wait for the Plasma session to settle, then open the fullscreen terminal
  # running the login session (which closes itself when done).
  loginLauncher = pkgs.writeShellScript "nixsurfer-update-login" ''
    sleep ${toString cfg.launchDelaySeconds}
    exec ${cfg.terminal} ${loginSession}
  '';

in {
  # NOTE (ADR-0018): the self-bumped standalone engine builds with enginePkgs.defaults —
  # an override of the options below only reaches the engine at the following switch.
  options.nixsurfer.updateEngine = {
    enable = lib.mkEnableOption "the login-triggered local update engine (ADR-0003/0004/0007/0018)";

    workDir = lib.mkOption {
      type = lib.types.str; default = enginePkgs.defaults.workDir;
      description = "Root holding ./repo (config clone), ./fleet-logs (ledger clone) and ./engine-next (staged self-bump).";
    };
    configRepoUrl = lib.mkOption {
      type = lib.types.str; default = enginePkgs.defaults.configRepoUrl;
      description = "Config repo, pulled READ-ONLY with configKeyFile (ADR-0006).";
    };
    logsRepoUrl = lib.mkOption {
      type = lib.types.str; default = enginePkgs.defaults.logsRepoUrl;
      description = "Ledger repo, write-scoped to this repo only via logsKeyFile (ADR-0007).";
    };
    branch = lib.mkOption {
      type = lib.types.str; default = enginePkgs.defaults.branch;
      description = "Config branch tracked.";
    };
    configKeyFile = lib.mkOption {
      type = lib.types.str; default = enginePkgs.defaults.configKeyFile;
      description = "Read-only config deploy key, staged at install via --extra-files (ADR-0006).";
    };
    logsKeyFile = lib.mkOption {
      type = lib.types.str; default = enginePkgs.defaults.logsKeyFile;
      description = "Write deploy key for fleet-logs, staged at install via --extra-files (ADR-0006).";
    };
    strictHostKeyChecking = lib.mkOption {
      type = lib.types.enum [ "yes" "accept-new" ]; default = enginePkgs.defaults.strictHostKeyChecking;
      description = "yes (recommended) with pinned knownHosts; accept-new only if you don't pin.";
    };
    builderPoke = lib.mkOption {
      type = lib.types.str; default = enginePkgs.defaults.builderPoke;
      description = ''
        URL a mesh peer publishes to when it wants the estate builder to build what is on the
        config branch (manamesh docs/runbook-nixcache.md). The builder is summoned, never polled,
        so this is how a commit nobody announced gets pre-built. The user half asks it on the
        user's say-so when `plan` finds an update that is not pre-built. "" = nothing to ask.
      '';
    };
    terminal = lib.mkOption {
      type = lib.types.str; default = "${pkgs.kitty}/bin/kitty --start-as=fullscreen --";
      description = ''
        Terminal + arg prefix that runs nixsurfer-update at login. kitty is used because it opens
        fullscreen with focus and CLOSES when the script exits (so the update window disappears when
        done) — behaviour the desktop's default terminal didn't give us cleanly.
      '';
    };
    launchDelaySeconds = lib.mkOption {
      type = lib.types.int; default = 3;
      description = ''
        Seconds to wait before opening the update window, so the Plasma session finishes its
        login transition first — otherwise the window can open before the desktop is ready.
      '';
    };
    preLaunch = lib.mkOption {
      type = lib.types.nullOr lib.types.str; default = null;
      description = ''
        Command run in the login terminal BEFORE the orchestrator. Not an engine setting — the
        engine never sees it — so it takes effect at the switch that sets it. Used by
        modules/credential-store.nix for nixsurfer-unlock (ADR-0022): the store has to open
        before anything asks for a token. Its exit code never stops the update run; a refusal
        (exit 1) is called out instead of swallowed.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [
      nixsurfer-update nixsurfer-update-priv
      pkgs.kitty pkgs.git pkgs.jq pkgs.nix-output-monitor
    ];

    # Pin GitHub's host keys so StrictHostKeyChecking=yes has an authoritative match (fail closed
    # on key change). Copied from manamesh/modules/deploy-pull.nix.
    programs.ssh.knownHosts = {
      github-ed25519 = {
        hostNames = [ "github.com" ];
        publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl";
      };
      github-ecdsa = {
        hostNames = [ "github.com" ];
        publicKey = "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBEmKSENjQEezOmxkZMy7opKgwFB9nkt5YRrYMjNuG5N87uRgg6CLrbo5wAdT/y6v0mKV0U2w0WZ2YB/++Tpockg=";
      };
      github-rsa = {
        hostNames = [ "github.com" ];
        publicKey = "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQCj7ndNxQowgcQnjshcLrqPEiiphnt+VTTvDP6mHBL9j1aNUkY4Ue1gvwnGLVlOhGeYrnZaMgRK6+PKCUXaDbC7qtbW8gIkhL7aGCsOr/C56SJMy/BCZfxd1nWzAOxSDPgVsmerOBYfNqltV9/hWCqBywINIR+5dIg6JTJ72pcEpEjcYgXkE2YEFXV1JHnsKgbLWNlhScqb2UmyRkQyytRLtL+38TGxkxCflmO+5Z8CSSNY7GidjMIZ7Q4zMjA2n1nGrlTDkzwDCsw+wqFPGQA179cnfGWOWRVruj16z6XyvxvjJwbz0wQZ75XK5tKSb7FNyeIEs4TT4jk+S4dhPeAUC5y+bDYirYgM4GC7uEnztnZyaVWQ7B381AK4Qdrwt51ZqExKbQpTUNn+EjqoTwvqNj4kqx5QUCI0ThS/YkOxJCXmPUWZbhjpCg56i+2aB6CmK2JGhn57K5mj0MNdBXA4/WnwH6XoPWJzK5Nyu2zB3nAZp+S5hpQs+p1vN1/wsjk=";
      };
    };

    # EXACT-ARGV NOPASSWD: daniel may run only these six argvs, nothing else (no wildcard ⇒ no
    # arbitrary-arg escalation). Stable /run/current-system/sw path, not a churny /nix/store one.
    security.sudo.extraRules = [
      {
        users = [ "daniel" ];
        commands = [
          { command = "/run/current-system/sw/bin/nixsurfer-update-priv check";   options = [ "NOPASSWD" ]; }
          { command = "/run/current-system/sw/bin/nixsurfer-update-priv prepare"; options = [ "NOPASSWD" ]; }
          { command = "/run/current-system/sw/bin/nixsurfer-update-priv plan";    options = [ "NOPASSWD" ]; }
          { command = "/run/current-system/sw/bin/nixsurfer-update-priv apply";   options = [ "NOPASSWD" ]; }
          { command = "/run/current-system/sw/bin/nixsurfer-update-priv reboot";  options = [ "NOPASSWD" ]; }
          { command = "/run/current-system/sw/bin/nixsurfer-update-priv reap";    options = [ "NOPASSWD" ]; }
        ];
      }
    ];

    systemd.tmpfiles.rules = [ "d ${cfg.workDir} 0700 root root - -" ];

    # Open a terminal running nixsurfer-update at EVERY Plasma login (per-user, as daniel). KDE only
    # honours autostart entries whose OnlyShowIn names KDE — a GNOME value here would SILENTLY skip
    # the updater, so the whole engine would never fire. (XDG_CURRENT_DESKTOP=KDE in a Plasma session,
    # regardless of GDM being the display manager.) See ADR-0014.
    environment.etc."xdg/autostart/nixsurfer-update.desktop".text = ''
      [Desktop Entry]
      Type=Application
      Name=nixsurfer update
      Comment=Check for and install system updates (consented)
      Exec=${loginLauncher}
      Terminal=false
      OnlyShowIn=KDE;
      NoDisplay=true
    '';
  };
}
