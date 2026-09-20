# modules/engine-package.nix — builds the engine's two scripts OUTSIDE the module system,
# so the self-bump can `nix build .#engine` from a pulled commit without evaluating the
# whole nixosConfiguration (seconds, not minutes — ADR-0018). update-engine.nix imports
# this same file, so module and standalone builds produce IDENTICAL derivations whenever
# nixpkgs and the settings match.
#
# `defaults` is the single source of truth for the engine settings: the module options
# default to these, and the standalone `.#engine` output builds with EXACTLY these. An
# override in a machine's module config therefore does not reach a self-bumped engine
# until the switch lands — keep engine-critical settings at their defaults (ADR-0018).
{
  defaults = {
    workDir = "/var/lib/nixsurfer"; # holds ./repo, ./fleet-logs and the staged ./engine-next
    configRepoUrl = "git@github.com:TraceKotae/nixsurfer.git";
    logsRepoUrl = "git@github.com:TraceKotae/fleet-logs.git";
    branch = "main";
    configKeyFile = "/etc/nixsurfer/deploy-key";
    logsKeyFile = "/etc/nixsurfer/logs-key";
    strictHostKeyChecking = "yes";
  };

  mkEngine = { pkgs, settings }: rec {
    # --- root wrapper: `nixsurfer-update-priv check | prepare | apply | reboot` ------------
    nixsurfer-update-priv = pkgs.writeShellApplication {
      name = "nixsurfer-update-priv";
      runtimeInputs = with pkgs; [ git openssh jq gnugrep gnused coreutils systemd util-linux ];
      text = ''
        # writeShellApplication sets: set -euo pipefail
        export HOME=/root
        export PATH=/run/current-system/sw/bin:$PATH  # current system's nix / nix-env / switch-to-configuration

        WORK="${settings.workDir}"
        REPO="$WORK/repo"
        FLEETLOGS="$WORK/fleet-logs"
        HOST=nixsurfer
        BRANCH="${settings.branch}"
        mkdir -p "$WORK"

        KEY_CONFIG="${settings.configKeyFile}"
        KEY_LOGS="${settings.logsKeyFile}"
        SHKC="${settings.strictHostKeyChecking}"
        SSH_CONFIG="ssh -i $KEY_CONFIG -o IdentitiesOnly=yes -o StrictHostKeyChecking=$SHKC"
        SSH_LOGS="ssh -i $KEY_LOGS -o IdentitiesOnly=yes -o StrictHostKeyChecking=$SHKC -o ConnectTimeout=10"

        log() { echo "[nixsurfer-update] $*" >&2; }  # human progress on STDERR; STDOUT = tokens (check/prepare) + the build's json feed (apply)
        gen_num() { readlink /nix/var/nix/profiles/system 2>/dev/null | grep -oE '[0-9]+' | head -1 || echo '?'; }

        # Flatpaks are reconciled and updated HERE, after a live activation — never inside one.
        # nix-flatpak's reconcile unit is deliberately unhooked from default.target
        # (modules/flatpak.nix, ADR-0024) so an unreachable Flathub can't make switch-to-configuration
        # exit non-zero, which this script reads as a failed activation and answers with a rollback.
        # Called AFTER the ledger is written, so a 400 MB Flathub download can neither delay nor
        # pollute the record of a system update that already succeeded; everything here can only log.
        # Same division of labour NixMain draws in `zcli update` — install declaratively, update from
        # the update command — which on this machine is the one attended moment there is (ADR-0003).
        flatpak_sync() { # $1=buildlog
          command -v flatpak >/dev/null 2>&1 || return 0
          log "reconciling and updating Flatpaks…"
          systemctl start flatpak-managed-install.service >>"$1" 2>&1 \
            || log "flatpak reconcile failed — continuing (the boot timer retries)"
          flatpak --system --noninteractive update >>"$1" 2>&1 \
            || log "flatpak update failed — continuing"
        }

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
          if ! clone_if_missing "$FLEETLOGS" "${settings.logsRepoUrl}" "$SSH_LOGS"; then
            log "fleet-logs unreachable — skipping ledger (the update result stands)"; return 0
          fi
          ts=$(date -u +%Y%m%dT%H%M%SZ)
          dir="$FLEETLOGS/$HOST"; mkdir -p "$dir"
          f="$dir/''${ts}_$1.log"
          { echo "timestamp: $ts"; echo "host: $HOST"; echo "generations: $2";
            echo "outcome: $1"; echo "---";
            # Cap the body (ADR-0021): fleet-logs is append-only and grows forever, and a
            # kernel-compile week's build log is tens of thousands of lines. Errors live at
            # the END, so an oversized body keeps a head for context and a generous tail
            # for diagnosis.
            n=$(wc -l < "$3" 2>/dev/null || echo 0); n=''${n:-0}
            if [ "$n" -gt 3000 ]; then
              head -n 500 "$3" 2>/dev/null || true
              echo "[ledger cap: $((n - 2500)) lines omitted]"
              tail -n 2000 "$3" 2>/dev/null || true
            else
              cat "$3" 2>/dev/null || true
            fi; } > "$f"
          ( set +e
            # Self-heal a wedged clone: an interrupted `pull --rebase` (session killed / suspend)
            # left .git/rebase-merge + a DETACHED head, after which the old `push HEAD:$br` became
            # the invalid `HEAD:HEAD` and every entry stranded locally (nixsurfer, 07-10→07-15). So
            # clear any stray rebase, pin to $BRANCH, and push the branch explicitly (never HEAD:HEAD).
            git -C "$FLEETLOGS" rebase --abort 2>/dev/null
            rm -rf "''${FLEETLOGS:?}/.git/rebase-merge" "''${FLEETLOGS:?}/.git/rebase-apply" 2>/dev/null
            git -C "$FLEETLOGS" checkout -q -B "$BRANCH" 2>/dev/null
            GIT_SSH_COMMAND="$SSH_LOGS" git -C "$FLEETLOGS" add "$f"
            GIT_SSH_COMMAND="$SSH_LOGS" git -C "$FLEETLOGS" \
              -c user.email=nixsurfer@fleet -c user.name=nixsurfer commit -q -m "$HOST $1 $ts" || true
            # Retry reconcile+push a few times to ride out a transient DNS/network blip. If every
            # attempt fails the entry stays committed locally and the NEXT run republishes it (push
            # $BRANCH sends ALL queued commits) — a blip never strands or wedges the ledger; it
            # self-catches-up. (SSH_LOGS carries ConnectTimeout so an unreachable host fails fast.)
            pushed=0
            for _ in 1 2 3; do
              if ! GIT_SSH_COMMAND="$SSH_LOGS" git -C "$FLEETLOGS" pull --rebase -q origin "$BRANCH"; then
                git -C "$FLEETLOGS" rebase --abort 2>/dev/null
                rm -rf "''${FLEETLOGS:?}/.git/rebase-merge" "''${FLEETLOGS:?}/.git/rebase-apply" 2>/dev/null
              fi
              if GIT_SSH_COMMAND="$SSH_LOGS" git -C "$FLEETLOGS" push -q origin "$BRANCH"; then pushed=1; break; fi
              sleep 3
            done
            [ "$pushed" = 1 ] || log "ledger push failed after retries — kept locally, will publish next run." ) || true
        }

        # =====================================================================================
        cmd="''${1:-}"
        case "$cmd" in
          check)
            # Cheap pre-consent check — git rev only, NO eval (ADR-0003). Root pulls; the user holds no key.
            clone_if_missing "$REPO" "${settings.configRepoUrl}" "$SSH_CONFIG" "$BRANCH" \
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

          prepare)
            # Engine self-bump, stage 1 (ADR-0018), post-consent. When the engine files changed
            # between the RUNNING system's rev and the pulled HEAD, build ONLY the engine package
            # from the new commit (standalone flake output — no nixosConfiguration eval) and
            # stage it at $WORK/engine-next (the out-link doubles as the GC root). STDOUT tokens:
            #   ENGINE-UNCHANGED     — nothing to do, run continues on the current engine
            #   ENGINE <store-path>  — staged; the UI execs <path>/bin/nixsurfer-update
            # Fail-open: any error exits nonzero and the UI continues on the current engine —
            # the full system build renders the real verdict either way.
            running=$(nixos-version --json | jq -r '.configurationRevision // empty')
            if [ -n "$running" ] && git -C "$REPO" cat-file -e "$running" 2>/dev/null; then
              if git -C "$REPO" diff --quiet "$running" HEAD -- \
                   modules/update-engine.nix modules/nixsurfer-update.py modules/engine-package.nix; then
                rm -f "$WORK/engine-next"   # no bump due ⇒ nothing staged may linger
                echo "ENGINE-UNCHANGED"; exit 0
              fi
            fi
            log "the update engine itself changed — building it first…"
            if nix build "$REPO#engine" --out-link "$WORK/engine-next" 2>&1 | sed 's/^/[engine-build] /' >&2; then
              echo "ENGINE $(readlink -f "$WORK/engine-next")"; exit 0
            fi
            log "engine build failed — this run continues on the current engine"
            exit 1
            ;;

          apply)
            # Engine self-bump, stage 2 (ADR-0018). If `prepare` staged a different engine, hand
            # THIS apply to it — we are already root, so a direct exec keeps the sudoers argv
            # pinned (no second sudo). Path equality is the loop guard: the staged engine's own
            # apply sees itself and falls through, consuming the link so nothing stale lingers.
            # INVARIANT for every future version: this block stays FIRST in apply and nothing
            # before it writes to STDOUT (the relaunched-UI ↔ old-priv window carries only
            # stderr logs). NIXSURFER_NO_BUMP=1 skips the hand-over (break-glass).
            if [ -z "''${NIXSURFER_NO_BUMP:-}" ]; then
              next="$WORK/engine-next/bin/nixsurfer-update-priv"
              if [ -e "$next" ]; then
                tgt=$(readlink -f "$next" 2>/dev/null || true)
                me=$(readlink -f "$0" 2>/dev/null || true)
                if [ -n "$tgt" ] && [ -x "$tgt" ] && [ "$tgt" != "$me" ]; then
                  log "switching to the updated engine for this run"
                  exec "$tgt" apply
                fi
              fi
              rm -f "$WORK/engine-next"
            fi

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
            buildlog=$(mktemp /tmp/nixsurfer-build.XXXXXX.log)
            rm -f "$WORK/result"

            log "building the new configuration…"
            # Stream the build's internal-json feed to STDOUT — the orchestrator renders it as the
            # live progress bar (packages done/total, download + compile stats) — while a side
            # filter distils the SAME stream into $buildlog for the ledger (ADR-0021): msg + start
            # events at level<=3 (errors, "copying path … from …", "building ….drv") and per-drv
            # build-log lines (result type 101), nothing else. The raw feed is dominated by
            # progress ticks (∝ bytes moved — 11.8 GB on the 2026-07-31 substitution week) and
            # never touches the disk; the old post-hoc `nom --json` re-render (O(feed), ~50 min
            # single-core on that same week) is gone with it. `tee -p` shrugs off a dying filter,
            # so the display feed and the build verdict can never be hurt by the ledger side; the
            # build's success stays its OWN exit code ($brc). The filter writes to .part and mv's
            # into place on exit — the bounded poll below is the only synchronization needed
            # (bash does not let us `wait` on a process substitution spawned inside a pipeline).
            t0=$(date -u +%s)
            brc=0
            nix build "$ATTR" --out-link "$WORK/result" --log-format internal-json -v 2>&1 \
              | tee -p >( { jq -Rr '
                    if startswith("@nix ") then
                      ( ltrimstr("@nix ") | fromjson? // {}
                        | if .action == "msg" and ((.level // 9) <= 3) then (.msg // empty)
                          elif .action == "start" and ((.level // 9) <= 3) then (.text // empty)
                          elif .action == "result" and .type == 101 then ((.fields[0] // empty) | tostring)
                          else empty end )
                    else . end
                    | select(. != "")' > "$buildlog.part" 2>/dev/null || true; } \
                  ; mv -f "$buildlog.part" "$buildlog" 2>/dev/null || true ) \
              || brc=$?
            t1=$(date -u +%s)
            # .part exists from build start; its disappearance = the filter is done (<=10 s grace).
            tries=0
            while [ -e "$buildlog.part" ] && [ "$tries" -lt 50 ]; do sleep 0.2; tries=$((tries + 1)); done
            [ -s "$buildlog" ] || echo "(the ledger filter produced no output — see the session journal)" > "$buildlog"

            # Cache-vs-local, first-class in every entry (what the nixcache runbook's tracking
            # recipe previously grepped out of the rendered log).
            subst_all=$(grep -c "^copying path '" "$buildlog" 2>/dev/null || true); subst_all=''${subst_all:-0}
            subst_cache=$(grep -c "from 'http://nixcache\.manamesh\.org" "$buildlog" 2>/dev/null || true); subst_cache=''${subst_cache:-0}
            built_local=$(grep -c "^building '/nix/store/" "$buildlog" 2>/dev/null || true); built_local=''${built_local:-0}
            summary="$subst_all paths substituted ($subst_cache from the estate cache), $built_local derivations built locally, $((t1 - t0))s wall"
            log "build summary: $summary"
            { echo "build-summary: $summary"; echo "---"; cat "$buildlog"; } > "$buildlog.hdr" \
              && mv -f "$buildlog.hdr" "$buildlog"

            if [ "$brc" != 0 ]; then
              # An interrupt (Ctrl-C / killed session) is not a broken commit — record it
              # honestly so the fleet ledger separates "someone stopped it" from "won't build".
              if [ "$brc" = 130 ] || grep -q "interrupted by the user" "$buildlog" 2>/dev/null; then
                log "BUILD INTERRUPTED — nothing changed."
                write_ledger interrupted "$old_gen->$old_gen" "$buildlog"; exit 1
              fi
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
                flatpak_sync "$buildlog"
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

          reap)
            # Best-effort Nextcloud desktop-trash reaper, surfaced + ledgered at each login. The
            # reap logic and per-account details live in the Nextcloud module, exposed at a STABLE
            # path so this (Nextcloud-agnostic) engine just calls it by name (ADR-0018); an absent
            # path ⇒ nothing to do. STDOUT: "REAPED<TAB>files<TAB>bytes" or "REAP-SKIPPED". Never
            # fails the login — the reaper is best-effort and so are we.
            REAP=/run/current-system/sw/bin/nextcloud-reap-trash
            [ -x "$REAP" ] || { echo "REAP-SKIPPED"; exit 0; }
            rlog=$(mktemp /tmp/nixsurfer-reap.XXXXXX.log)
            rf=0; rb=0
            if rout=$("$REAP" 2>"$rlog"); then
              rf=$(printf '%s' "$rout" | cut -f1); rb=$(printf '%s' "$rout" | cut -f2)
            fi
            [ -n "$rf" ] || rf=0; case "$rf" in *[!0-9]*) rf=0 ;; esac
            [ -n "$rb" ] || rb=0; case "$rb" in *[!0-9]*) rb=0 ;; esac
            if [ "$rf" -gt 0 ]; then
              { echo "files: $rf"; echo "bytes: $rb"; echo "---"; cat "$rlog" 2>/dev/null || true; } > "$rlog.full"
              write_ledger reaped-trash "$rf files / $rb bytes" "$rlog.full"
              rm -f "$rlog.full"
            fi
            rm -f "$rlog"
            printf 'REAPED\t%s\t%s\n' "$rf" "$rb"
            exit 0
            ;;

          *)
            echo "usage: nixsurfer-update-priv check|prepare|apply|reboot" >&2; exit 64 ;;
        esac
      '';
    };

    # --- user orchestrator: `nixsurfer-update` (Python/Rich) -------------------------------
    # Packaged exactly like ~/zaneyos/modules/home/nc-repo-sync.nix: writePython3Bin (+ rich),
    # then wrapProgram to inject the runtime PATH (setuid sudo + systemctl).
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
          --prefix PATH : "/run/wrappers/bin:${pkgs.lib.makeBinPath [ pkgs.systemd pkgs.coreutils ]}"
      '';
    };

    # Combined output for `nix build .#engine` — what `prepare` stages and the halves
    # re-exec from (ADR-0018).
    engine = pkgs.symlinkJoin {
      name = "nixsurfer-engine";
      paths = [ nixsurfer-update nixsurfer-update-priv ];
    };
  };
}
