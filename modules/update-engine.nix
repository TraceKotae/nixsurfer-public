# modules/update-engine.nix — the ONLY bespoke code in nixsurfer (ADR-0003/0004/0007).
#
# Login-triggered, user-consented, LOCAL update engine. At every GNOME login a terminal
# (gnome-console) opens and runs `nixsurfer-login` as the user. That orchestrator greets,
# waits for the network, and asks for consent — but every privileged step (the git pull with
# the root-only deploy key, the build/activate/rollback, the ledger push) runs in the root
# wrapper `nixsurfer-update`, invoked passwordlessly via sudo. The user never types a password
# and never holds repo write access: the pull uses the READ-ONLY config key, and only the
# separate logs key can write — and only the fleet-logs repo (ADR-0006/0007 guardrail).
#
# CRUX (ADR-0004) — evaluate EXACTLY ONCE: `apply` runs `nixos-rebuild build` to produce
# ./result, then activates that built toplevel directly via `nix-env --set` +
# `result/bin/switch-to-configuration` — the same two operations stock `nixos-rebuild switch`
# performs internally (verified against nixos-rebuild-ng 26.05), but with NO second evaluation.
# A bare `nixos-rebuild switch --flake` would re-evaluate, which on this 8 GB Surface is the
# slow thing we refuse to pay twice.
{ config, lib, pkgs, ... }:

let
  cfg = config.nixsurfer.updateEngine;

  # --- root wrapper: `nixsurfer-update check | apply` --------------------------------------
  nixsurfer-update = pkgs.writeShellApplication {
    name = "nixsurfer-update";
    runtimeInputs = with pkgs; [ git openssh jq gnugrep coreutils systemd ];
    text = ''
      # writeShellApplication already sets: set -euo pipefail
      export HOME=/root
      # Prepend the running system's profile so nixos-rebuild / nix-env / nixos-version /
      # systemctl / switch-to-configuration deps all resolve to the CURRENT system (house
      # pattern from manamesh/modules/deploy-pull.nix).
      export PATH=/run/current-system/sw/bin:$PATH

      WORK="${cfg.workDir}"
      REPO="$WORK/repo"
      FLEETLOGS="$WORK/fleet-logs"
      HOST=nixsurfer
      BRANCH="${cfg.branch}"
      mkdir -p "$WORK"

      KEY_CONFIG="${cfg.configKeyFile}"
      KEY_LOGS="${cfg.logsKeyFile}"
      SHKC="${cfg.strictHostKeyChecking}"
      # IdentitiesOnly=yes: use ONLY the -i key (the two repos use different keys; never let
      # ssh offer the wrong one). StrictHostKeyChecking from pinned knownHosts (fail closed).
      SSH_CONFIG="ssh -i $KEY_CONFIG -o IdentitiesOnly=yes -o StrictHostKeyChecking=$SHKC"
      SSH_LOGS="ssh -i $KEY_LOGS -o IdentitiesOnly=yes -o StrictHostKeyChecking=$SHKC"

      # Human progress to STDERR so STDOUT carries only machine tokens the orchestrator parses.
      log() { echo "[nixsurfer-update] $*" >&2; }

      gen_num() { readlink /nix/var/nix/profiles/system 2>/dev/null | grep -oE '[0-9]+' | head -1 || echo '?'; }

      clone_if_missing() { # $1=dir $2=url $3=ssh-cmd [$4=branch]
        if [ ! -d "$1/.git" ]; then
          log "cloning $2 -> $1"
          rm -rf "$1"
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

      # Ledger (ADR-0007): append-only, per-host folder, best-effort. NEVER fails the caller —
      # an offline laptop keeps the log locally and ships the backlog next run.
      write_ledger() { # $1=outcome $2=gens(old->new) $3=nixlog-file(may be /dev/null)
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
          # Cheap pre-consent check — git rev only, NO eval (ADR-0003). Root does the pull
          # because the read-only deploy key is root-only; the user script holds no key.
          clone_if_missing "$REPO" "${cfg.configRepoUrl}" "$SSH_CONFIG" "$BRANCH" \
            || { log "config clone failed (offline?)"; exit 2; }
          GIT_SSH_COMMAND="$SSH_CONFIG" git -C "$REPO" fetch -q --prune origin "$BRANCH" \
            || { log "fetch failed (offline?)"; exit 2; }
          # Read-only mirror: can't diverge, so hard-reset to origin is the robust idiom.
          git -C "$REPO" checkout -q "$BRANCH" 2>/dev/null \
            || git -C "$REPO" checkout -q -b "$BRANCH" "origin/$BRANCH"
          git -C "$REPO" reset -q --hard "origin/$BRANCH"

          head=$(git -C "$REPO" rev-parse HEAD)
          short=$(git -C "$REPO" rev-parse --short HEAD)
          subject=$(git -C "$REPO" log -1 --pretty=%s)
          # `// empty` so an unset/dirty configurationRevision becomes "" — never a 40-hex
          # match, so a dirty install always prompts once, then self-corrects (ADR-0003).
          running=$(nixos-version --json | jq -r '.configurationRevision // empty')

          if [ -n "$running" ] && [ "$head" = "$running" ]; then
            g=$(gen_num)
            write_ledger uptodate "$g->$g" /dev/null   # heartbeat / proof-of-life
            echo "UPTODATE $short"
            exit 0
          fi
          printf 'UPDATE-AVAILABLE\t%s\t%s\n' "$short" "$subject"
          exit 10
          ;;

        apply)
          # Build first (atomic). Eval + build happen HERE, post-consent. ./result appears in
          # $WORK — NOT in $REPO (keeps the flake tree clean) and we never activate from CWD
          # == toplevel (Nix issue 13367), so cd to $WORK is safe and deliberate.
          cd "$WORK" || { log "cannot cd to $WORK"; exit 1; }
          old_gen=$(gen_num)
          nixlog=$(mktemp /tmp/nixsurfer-apply.XXXXXX.log)

          log "building the new configuration (this is the slow step; full log follows)…"
          if ! nixos-rebuild build --flake "$REPO#$HOST" 2>&1 | tee "$nixlog"; then
            log "BUILD FAILED — nothing changed."
            write_ledger build-failed "$old_gen->$old_gen" "$nixlog"
            echo "BUILD-FAILED"; exit 1
          fi
          toplevel=$(readlink -f ./result)

          # Reboot required? Compare booted vs built kernel + initrd + kernel-modules. Any
          # difference can't be hot-swapped into a running kernel → must `boot` + reboot.
          reboot_required=0
          for c in kernel initrd kernel-modules; do
            booted=$(readlink -f "/run/booted-system/$c" 2>/dev/null || true)
            built=$(readlink -f "$toplevel/$c" 2>/dev/null || true)
            [ "$booted" != "$built" ] && reboot_required=1
          done

          # Register the new generation (this is what advances /nix/var/nix/profiles/system and
          # the boot menu). switch-to-configuration installs the systemd-boot entry itself,
          # gated by NIXOS_INSTALL_BOOTLOADER (0 = update, not a first-install reinstall).
          nix-env -p /nix/var/nix/profiles/system --set "$toplevel" >>"$nixlog" 2>&1

          if [ "$reboot_required" = 0 ]; then
            log "userspace-only change → activating live (switch)…"
            if NIXOS_INSTALL_BOOTLOADER=0 "$toplevel/bin/switch-to-configuration" switch 2>&1 | tee -a "$nixlog"; then
              new_gen=$(gen_num)
              write_ledger "updated_$old_gen->$new_gen" "$old_gen->$new_gen" "$nixlog"
              echo "UPDATED"; log "Done."
            else
              log "ACTIVATION FAILED — rolling back to the previous generation…"
              nix-env -p /nix/var/nix/profiles/system --switch-generation "$old_gen" >>"$nixlog" 2>&1 || true
              "$(readlink -f /nix/var/nix/profiles/system)/bin/switch-to-configuration" switch >>"$nixlog" 2>&1 || true
              write_ledger activation-failed_rolledback "$old_gen->$old_gen" "$nixlog"
              echo "ACTIVATION-FAILED-ROLLEDBACK"; exit 1
            fi
          else
            log "kernel/initrd/modules change → staging for next boot (boot)…"
            if ! NIXOS_INSTALL_BOOTLOADER=0 "$toplevel/bin/switch-to-configuration" boot 2>&1 | tee -a "$nixlog"; then
              log "BOOT-STAGE FAILED — rolling the profile back."
              nix-env -p /nix/var/nix/profiles/system --switch-generation "$old_gen" >>"$nixlog" 2>&1 || true
              write_ledger activation-failed_rolledback "$old_gen->$old_gen" "$nixlog"
              echo "ACTIVATION-FAILED-ROLLEDBACK"; exit 1
            fi
            new_gen=$(gen_num)
            write_ledger reboot-pending "$old_gen->$new_gen" "$nixlog"
            # apply shares the terminal's tty (sudo passes stdin) so it prompts directly —
            # this keeps the single build even on the kernel path (no second `apply` call).
            printf 'Reboot now to load the new kernel? [Y/n] '
            read -r ans || ans=Y
            case "''${ans:-Y}" in
              n*|N*) echo "REBOOT-PENDING"; log "New kernel staged. Reboot when ready to load it." ;;
              *)     log "Rebooting now…"; systemctl reboot ;;
            esac
          fi
          ;;

        *)
          echo "usage: nixsurfer-update check|apply" >&2; exit 64 ;;
      esac
    '';
  };

  # --- user-facing orchestrator shown in the terminal (ADR-0003; ENGLISH, technical) -------
  nixsurfer-login = pkgs.writeShellApplication {
    name = "nixsurfer-login";
    runtimeInputs = with pkgs; [ coreutils systemd gnugrep ];
    text = ''
      # Interactive: must never set -e/-u abort mid-prompt (writeShellApplication set them).
      set +e +u
      # /run/wrappers/bin first so `sudo` is the setuid wrapper, not a store binary.
      export PATH=/run/wrappers/bin:/run/current-system/sw/bin:$PATH
      UPDATE=/run/current-system/sw/bin/nixsurfer-update

      echo "nixsurfer update engine — $(date)"
      echo "Checking that you are online…"

      # (1) wait for network-online, max 5 min (Wi-Fi-only Surface; ADR-0011).
      if ! timeout 300 systemctl is-active --wait network-online.target >/dev/null 2>&1; then
        for _ in $(seq 1 60); do
          systemctl is-active --quiet network-online.target && break
          sleep 5
        done
      fi
      if ! systemctl is-active --quiet network-online.target; then
        echo "Still offline after 5 minutes — skipping the update check. See you next login."
        printf 'Press Enter to close. '; read -r _; exit 0
      fi

      echo "Online. Checking for updates…"
      # (2)+(3) cheap rev-only check (root pulls with the deploy key). STDOUT = token only.
      out=$(sudo "$UPDATE" check); rc=$?

      if [ "$rc" = 0 ]; then
        echo "Already up to date."
        printf 'Press Enter to close. '; read -r _; exit 0
      elif [ "$rc" != 10 ]; then
        echo "Update check failed (rc=$rc) — see the messages above. Will retry next login."
        printf 'Press Enter to close. '; read -r _; exit 1
      fi

      # rc == 10 → update available; parse the machine-readable line.
      line=$(echo "$out" | grep '^UPDATE-AVAILABLE' | head -1)
      short=$(echo "$line" | cut -f2)
      subject=$(echo "$line" | cut -f3-)
      printf 'Update available (%s: %s). Install now? [Y/n] ' "$short" "$subject"
      read -r ans
      case "''${ans:-Y}" in
        n*|N*) echo "Skipped. It will be offered again next login.";
               printf 'Press Enter to close. '; read -r _; exit 0 ;;
      esac

      # (4) consented → privileged build+activate; the full nix log streams to this terminal.
      echo "Installing. The full build/activation log follows — this can take a while."
      sudo "$UPDATE" apply
      arc=$?
      echo
      if [ "$arc" = 0 ]; then
        echo "Done."
      else
        echo "The update did not complete cleanly (rc=$arc). The previous generation is still active; details are above and in the fleet log."
      fi
      printf 'Press Enter to close. '; read -r _
    '';
  };

in {
  options.nixsurfer.updateEngine = {
    enable = lib.mkEnableOption "the login-triggered local update engine (ADR-0003/0004/0007)";

    workDir = lib.mkOption {
      type = lib.types.str;
      default = "/var/lib/nixsurfer";
      description = "Root holding ./repo (config clone) and ./fleet-logs (ledger clone).";
    };
    configRepoUrl = lib.mkOption {
      type = lib.types.str;
      default = "git@github.com:TraceKotae/nixsurfer.git";
      description = "Config repo, pulled READ-ONLY with configKeyFile (ADR-0006).";
    };
    logsRepoUrl = lib.mkOption {
      type = lib.types.str;
      default = "git@github.com:TraceKotae/fleet-logs.git";
      description = "Ledger repo, write-scoped to this repo only via logsKeyFile (ADR-0007).";
    };
    branch = lib.mkOption {
      type = lib.types.str;
      default = "main";
      description = "Config branch the engine tracks.";
    };
    configKeyFile = lib.mkOption {
      type = lib.types.str;
      default = "/etc/nixsurfer/deploy-key";
      description = "Read-only config deploy key, staged at install via --extra-files (ADR-0006).";
    };
    logsKeyFile = lib.mkOption {
      type = lib.types.str;
      default = "/etc/nixsurfer/logs-key";
      description = "Write deploy key for fleet-logs, staged at install via --extra-files (ADR-0006).";
    };
    strictHostKeyChecking = lib.mkOption {
      type = lib.types.enum [ "yes" "accept-new" ];
      default = "yes";
      description = "yes (recommended) with pinned knownHosts; accept-new only if you don't pin.";
    };
    terminal = lib.mkOption {
      type = lib.types.str;
      default = "${pkgs.gnome-console}/bin/kgx --wait --";
      description = "Terminal + arg prefix that runs nixsurfer-login at login.";
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ nixsurfer-update nixsurfer-login pkgs.gnome-console pkgs.git pkgs.jq ];

    # Pin GitHub's host keys so StrictHostKeyChecking=yes has an authoritative match and fails
    # closed on key change (no TOFU window). Copied from manamesh/modules/deploy-pull.nix.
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

    # EXACT-ARGV NOPASSWD: daniel may run only these two argvs, nothing else. No wildcard ⇒ the
    # user cannot smuggle arbitrary arguments to a root program. Path is the stable
    # /run/current-system/sw symlink (not a churny /nix/store path).
    security.sudo.extraRules = [
      {
        users = [ "daniel" ];
        commands = [
          { command = "/run/current-system/sw/bin/nixsurfer-update check"; options = [ "NOPASSWD" ]; }
          { command = "/run/current-system/sw/bin/nixsurfer-update apply"; options = [ "NOPASSWD" ]; }
        ];
      }
    ];

    # State dir, root-owned, 0700 (holds the two clones).
    systemd.tmpfiles.rules = [ "d ${cfg.workDir} 0700 root root - -" ];

    # Open a terminal running nixsurfer-login at EVERY GNOME login (per-user, as daniel).
    environment.etc."xdg/autostart/nixsurfer-login.desktop".text = ''
      [Desktop Entry]
      Type=Application
      Name=nixsurfer update
      Comment=Check for and install system updates (consented)
      Exec=${cfg.terminal} ${nixsurfer-login}/bin/nixsurfer-login
      Terminal=false
      OnlyShowIn=GNOME;
      X-GNOME-Autostart-enabled=true
      NoDisplay=true
    '';
  };
}
