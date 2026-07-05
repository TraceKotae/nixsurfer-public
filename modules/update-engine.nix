# modules/update-engine.nix — the bespoke update engine (ADR-0003/0004/0007).
#
# Two halves:
#   • nixsurfer-update       — USER-facing Python/Rich orchestrator (modules/nixsurfer-update.py),
#                              autostarted at every Plasma login and runnable by hand. Owns the UX:
#                              a 10s boot-settle countdown, a network gate, the consent prompt, a
#                              live build view (progress bar + download/compile stats parsed from the
#                              internal-json feed on the wrapper's stdout), and a sleep-to-close (no
#                              blocking `read`). Style mirrors ~/zaneyos/modules/home/nc-repo-sync.py.
#   • nixsurfer-update-priv  — ROOT wrapper (sudo NOPASSWD) doing every privileged step: the git
#                              pull with the read-only deploy key, the sleep-inhibited
#                              build/activate/rollback (a logind block lock keeps the tablet awake
#                              for the whole apply), and the fleet-logs ledger push. Signals the UI
#                              via EXIT CODES:
#                              0 = up to date / switched ok · 2 = kernel staged, reboot pending · 1 = fail.
#
# CRUX (ADR-0004) — evaluate EXACTLY ONCE: `apply` builds the toplevel, then activates
# that built ./result directly via `nix-env --set` + `switch-to-configuration` (the same two ops
# stock `nixos-rebuild switch` performs, verified against nixos-rebuild-ng 26.05), with no second eval.
{ config, lib, pkgs, ... }:

let
  cfg = config.nixsurfer.updateEngine;

  # --- root wrapper: `nixsurfer-update-priv check | apply | reboot` ------------------------
  nixsurfer-update-priv = pkgs.writeShellApplication {
    name = "nixsurfer-update-priv";
    runtimeInputs = with pkgs; [ git openssh jq gnugrep coreutils systemd nix-output-monitor util-linux ];
    text = ''
      # writeShellApplication sets: set -euo pipefail
      export HOME=/root
      export PATH=/run/current-system/sw/bin:$PATH  # current system's nix / nix-env / switch-to-configuration

      WORK="${cfg.workDir}"
      REPO="$WORK/repo"
      FLEETLOGS="$WORK/fleet-logs"
      HOST=nixsurfer
      BRANCH="${cfg.branch}"
      mkdir -p "$WORK"

      KEY_CONFIG="${cfg.configKeyFile}"
      KEY_LOGS="${cfg.logsKeyFile}"
      SHKC="${cfg.strictHostKeyChecking}"
      SSH_CONFIG="ssh -i $KEY_CONFIG -o IdentitiesOnly=yes -o StrictHostKeyChecking=$SHKC"
      SSH_LOGS="ssh -i $KEY_LOGS -o IdentitiesOnly=yes -o StrictHostKeyChecking=$SHKC"

      log() { echo "[nixsurfer-update] $*" >&2; }  # human progress on STDERR; STDOUT = tokens (check) + the build's json feed (apply)
      gen_num() { readlink /nix/var/nix/profiles/system 2>/dev/null | grep -oE '[0-9]+' | head -1 || echo '?'; }

      clone_if_missing() { # $1=dir $2=url $3=ssh-cmd [$4=branch]
        if [ ! -d "$1/.git" ]; then
          log "cloning $2 -> $1"; rm -rf "$1"
          if [ -n "''${4:-}" ]; then
            GIT_SSH_COMMAND="$3" git clone --branch "$4" --single-branch "$2" "$1" || return 1
          else
            GIT_SSH_COMMAND="$3" git clone "$2" "$1" || return 1
          fi
        fi
        git config --global --add safe.directory "$1" 2>/dev/null || true
        GIT_SSH_COMMAND="$3" git -C "$1" remote set-url origin "$2" || return 1
        return 0
      }

      # Ledger (ADR-0007): append-only, per-host folder, best-effort — never fails the caller.
      write_ledger() { # $1=outcome $2=gens $3=logfile(may be /dev/null)
        if ! clone_if_missing "$FLEETLOGS" "${cfg.logsRepoUrl}" "$SSH_LOGS"; then
          log "fleet-logs unreachable — skipping ledger (the update result stands)"; return 0
        fi
        ts=$(date -u +%Y%m%dT%H%M%SZ)
        dir="$FLEETLOGS/$HOST"; mkdir -p "$dir"
        f="$dir/''${ts}_$1.log"
        { echo "timestamp: $ts"; echo "host: $HOST"; echo "generations: $2";
          echo "outcome: $1"; echo "---"; cat "$3" 2>/dev/null || true; } > "$f"
        ( set +e
          br=$(git -C "$FLEETLOGS" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "$BRANCH")
          GIT_SSH_COMMAND="$SSH_LOGS" git -C "$FLEETLOGS" add "$f"
          GIT_SSH_COMMAND="$SSH_LOGS" git -C "$FLEETLOGS" \
            -c user.email=nixsurfer@fleet -c user.name=nixsurfer commit -q -m "$HOST $1 $ts" || true
          GIT_SSH_COMMAND="$SSH_LOGS" git -C "$FLEETLOGS" pull --rebase -q origin "$br" || true
          GIT_SSH_COMMAND="$SSH_LOGS" git -C "$FLEETLOGS" push -q origin "HEAD:$br" \
            || log "ledger push failed (offline?) — kept locally, will publish next run." ) || true
      }

      # =====================================================================================
      cmd="''${1:-}"
      case "$cmd" in
        check)
          # Cheap pre-consent check — git rev only, NO eval (ADR-0003). Root pulls; the user holds no key.
          clone_if_missing "$REPO" "${cfg.configRepoUrl}" "$SSH_CONFIG" "$BRANCH" \
            || { log "config clone failed (offline?)"; exit 2; }
          GIT_SSH_COMMAND="$SSH_CONFIG" git -C "$REPO" fetch -q --prune origin "$BRANCH" \
            || { log "fetch failed (offline?)"; exit 2; }
          git -C "$REPO" checkout -q "$BRANCH" 2>/dev/null \
            || git -C "$REPO" checkout -q -b "$BRANCH" "origin/$BRANCH"
          git -C "$REPO" reset -q --hard "origin/$BRANCH"   # read-only mirror; can't diverge

          head=$(git -C "$REPO" rev-parse HEAD)
          short=$(git -C "$REPO" rev-parse --short HEAD)
          subject=$(git -C "$REPO" log -1 --pretty=%s)
          running=$(nixos-version --json | jq -r '.configurationRevision // empty')

          if [ -n "$running" ] && [ "$head" = "$running" ]; then
            g=$(gen_num); write_ledger uptodate "$g->$g" /dev/null   # heartbeat / proof-of-life
            echo "UPTODATE $short"; exit 0
          fi
          printf 'UPDATE-AVAILABLE\t%s\t%s\n' "$short" "$subject"; exit 10
          ;;

        apply)
          # Keep the machine AWAKE for the whole build+activate: PowerDevil's idle suspend goes
          # through logind, and a block-mode inhibitor makes logind refuse it (Plasma's battery
          # widget shows the who/why). Probe first and re-exec exactly once under the lock — if
          # logind can't grant it, updating uninhibited beats not updating at all.
          if [ -z "''${NIXSURFER_INHIBITED:-}" ]; then
            if systemd-inhibit --what=sleep --who="nixsurfer update" --why="probe" --mode=block true 2>/dev/null; then
              export NIXSURFER_INHIBITED=1
              log "sleep is blocked while the update runs"
              exec systemd-inhibit --what=sleep:idle:handle-lid-switch --who="nixsurfer update" \
                --why="System update in progress" --mode=block "$0" apply
            fi
            log "sleep inhibition unavailable — continuing without it"
          fi

          # Build first (atomic) — eval+build happen HERE, post-consent. ./result lands in $WORK (NOT
          # $REPO: keeps the flake tree clean and avoids activating from CWD==toplevel, Nix #13367).
          cd "$WORK" || { log "cannot cd to $WORK"; exit 1; }
          old_gen=$(gen_num)
          ATTR="$REPO#nixosConfigurations.$HOST.config.system.build.toplevel"
          buildjson=$(mktemp /tmp/nixsurfer-build.XXXXXX.json)
          buildlog=$(mktemp /tmp/nixsurfer-build.XXXXXX.log)
          rm -f "$WORK/result"

          log "building the new configuration…"
          # Stream the build's internal-json feed to STDOUT — the orchestrator renders it as the
          # live progress bar (packages done/total, download + compile stats) — while tee keeps a
          # copy for the ledger. The build's success is its OWN exit code ($brc); the display side
          # can never affect the result.
          brc=0
          nix build "$ATTR" --out-link "$WORK/result" --log-format internal-json -v 2>&1 \
            | tee "$buildjson" || brc=$?
          nom --json < "$buildjson" > "$buildlog" 2>&1 || cp "$buildjson" "$buildlog"  # plain log for the ledger

          if [ "$brc" != 0 ]; then
            log "BUILD FAILED — nothing changed."
            write_ledger build-failed "$old_gen->$old_gen" "$buildlog"; exit 1
          fi
          toplevel=$(readlink -f "$WORK/result")

          reboot_required=0
          for c in kernel initrd kernel-modules; do
            booted=$(readlink -f "/run/booted-system/$c" 2>/dev/null || true)
            built=$(readlink -f "$toplevel/$c" 2>/dev/null || true)
            [ "$booted" != "$built" ] && reboot_required=1
          done

          nix-env -p /nix/var/nix/profiles/system --set "$toplevel" >>"$buildlog" 2>&1

          if [ "$reboot_required" = 0 ]; then
            log "userspace-only change → activating live (switch)…"
            if NIXOS_INSTALL_BOOTLOADER=0 "$toplevel/bin/switch-to-configuration" switch 2>&1 | tee -a "$buildlog"; then
              new_gen=$(gen_num)
              write_ledger "updated_$old_gen->$new_gen" "$old_gen->$new_gen" "$buildlog"
              log "Done."; exit 0
            else
              log "ACTIVATION FAILED — rolling back to the previous generation…"
              nix-env -p /nix/var/nix/profiles/system --switch-generation "$old_gen" >>"$buildlog" 2>&1 || true
              "$(readlink -f /nix/var/nix/profiles/system)/bin/switch-to-configuration" switch >>"$buildlog" 2>&1 || true
              write_ledger activation-failed_rolledback "$old_gen->$old_gen" "$buildlog"; exit 1
            fi
          else
            log "kernel/initrd/modules change → staging for next boot (boot)…"
            if ! NIXOS_INSTALL_BOOTLOADER=0 "$toplevel/bin/switch-to-configuration" boot 2>&1 | tee -a "$buildlog"; then
              log "BOOT-STAGE FAILED — rolling the profile back."
              nix-env -p /nix/var/nix/profiles/system --switch-generation "$old_gen" >>"$buildlog" 2>&1 || true
              write_ledger activation-failed_rolledback "$old_gen->$old_gen" "$buildlog"; exit 1
            fi
            new_gen=$(gen_num)
            write_ledger reboot-pending "$old_gen->$new_gen" "$buildlog"
            exit 2   # the user-facing orchestrator prompts for the reboot
          fi
          ;;

        reboot)
          log "rebooting to load the new kernel…"
          systemctl reboot
          ;;

        *)
          echo "usage: nixsurfer-update-priv check|apply|reboot" >&2; exit 64 ;;
      esac
    '';
  };

  # --- user orchestrator: `nixsurfer-update` (Python/Rich) ---------------------------------
  # Packaged exactly like ~/zaneyos/modules/home/nc-repo-sync.nix: writePython3Bin (+ rich), then
  # wrapProgram to inject the runtime PATH (setuid sudo + systemctl).
  nixsurfer-update = let
    py = pkgs.writers.writePython3Bin "nixsurfer-update" {
      libraries = [ pkgs.python3Packages.rich ];
      flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];
    } (builtins.readFile ./nixsurfer-update.py);
  in pkgs.symlinkJoin {
    name = "nixsurfer-update";
    paths = [ py ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      wrapProgram $out/bin/nixsurfer-update \
        --prefix PATH : "/run/wrappers/bin:${lib.makeBinPath [ pkgs.systemd pkgs.coreutils ]}"
    '';
  };

  # Autostart launcher: wait for the Plasma session to settle, then open the fullscreen terminal
  # running the orchestrator (which closes itself when done).
  loginLauncher = pkgs.writeShellScript "nixsurfer-update-login" ''
    sleep ${toString cfg.launchDelaySeconds}
    exec ${cfg.terminal} ${nixsurfer-update}/bin/nixsurfer-update
  '';

in {
  options.nixsurfer.updateEngine = {
    enable = lib.mkEnableOption "the login-triggered local update engine (ADR-0003/0004/0007)";

    workDir = lib.mkOption {
      type = lib.types.str; default = "/var/lib/nixsurfer";
      description = "Root holding ./repo (config clone) and ./fleet-logs (ledger clone).";
    };
    configRepoUrl = lib.mkOption {
      type = lib.types.str; default = "git@github.com:TraceKotae/nixsurfer.git";
      description = "Config repo, pulled READ-ONLY with configKeyFile (ADR-0006).";
    };
    logsRepoUrl = lib.mkOption {
      type = lib.types.str; default = "git@github.com:TraceKotae/fleet-logs.git";
      description = "Ledger repo, write-scoped to this repo only via logsKeyFile (ADR-0007).";
    };
    branch = lib.mkOption { type = lib.types.str; default = "main"; description = "Config branch tracked."; };
    configKeyFile = lib.mkOption {
      type = lib.types.str; default = "/etc/nixsurfer/deploy-key";
      description = "Read-only config deploy key, staged at install via --extra-files (ADR-0006).";
    };
    logsKeyFile = lib.mkOption {
      type = lib.types.str; default = "/etc/nixsurfer/logs-key";
      description = "Write deploy key for fleet-logs, staged at install via --extra-files (ADR-0006).";
    };
    strictHostKeyChecking = lib.mkOption {
      type = lib.types.enum [ "yes" "accept-new" ]; default = "yes";
      description = "yes (recommended) with pinned knownHosts; accept-new only if you don't pin.";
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

    # EXACT-ARGV NOPASSWD: daniel may run only these three argvs, nothing else (no wildcard ⇒ no
    # arbitrary-arg escalation). Stable /run/current-system/sw path, not a churny /nix/store one.
    security.sudo.extraRules = [
      {
        users = [ "daniel" ];
        commands = [
          { command = "/run/current-system/sw/bin/nixsurfer-update-priv check";  options = [ "NOPASSWD" ]; }
          { command = "/run/current-system/sw/bin/nixsurfer-update-priv apply";  options = [ "NOPASSWD" ]; }
          { command = "/run/current-system/sw/bin/nixsurfer-update-priv reboot"; options = [ "NOPASSWD" ]; }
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
