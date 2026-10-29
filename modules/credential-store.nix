# modules/credential-store.nix — nixsurfer's credentials behind one YubiKey touch (ADR-0022).
#
# The disk is not encrypted (ADR-0010) and the tablet travels in a bag, so everything on it that
# opens the estate — the admin SSH key, glab's two forge tokens, gh's GitHub token, the mesh
# identity, the Nextcloud app password and, since ADR-0028, KWallet with the desktop client's login
# in it — lives in ONE LUKS2 file, opened with a FIDO2 touch after login and
# mounted IN PLACE over the directories programs already use. Nothing opens it at boot:
# `nixsurfer-unlock` runs first in the login terminal, ahead of the update engine.
#
# The mechanism is NixMain's (zaneyos ADR-0006), re-derived rather than copied (ADR-0001), with no
# wait loop for a key. KWallet's daemons start at login, before the store, so nixsurfer-unlock
# restarts them once it has opened it — NixMain's keyring dance, for KWallet (ADR-0028).
#
# All stock systemd:
#   crypttab `noauto` → systemd-cryptsetup@nixsurfer\x2dstore.service. Not wanted at boot; the
#                        generator makes dev-mapper-nixsurfer\x2dstore.device require it, so
#                        whatever needs the device pulls the unlock in.
#   fileSystems noauto → the store at /var/lib/nixsurfer-store + one bind per credential directory.
#   nixsurfer-store.target → every mount, then the mesh.
#
# The mesh is off boot and requires its bind: NetBird's state directory IS its identity, so a
# start without the store would run on an empty directory. Every plain-disk mountpoint is an
# EMPTY, IMMUTABLE directory (`chattr +i`, root 0755 — set once, ADR-0022), so a write while the
# store is closed fails instead of leaking; `nixsurfer-unlock` refuses to open over one that is
# not empty. The 0755 is load-bearing: nixsurfer-unlock runs as daniel, and a mountpoint it
# cannot LIST is one it refuses (unread is never fine) — so a root-only 0700 mountpoint would refuse
# forever. Measured 2026-09-20 against the pre-move /var/lib/netbird-mesh, which is 0700.
#
# ⚠ A LIVE switch restarts a CHANGED mount unit, and starting one pulls the unlock in (a touch).
# A NEW bind is left alone only while the store is CLOSED — `noauto` keeps it off local-fs.target.
# With the store OPEN, every switch re-starts nixsurfer-store.target (switch-to-configuration
# starts each active target), and that mounts the new bind on the spot: its directory must already
# exist inside the store, or the mount fails, the activation reports failure and the update engine
# rolls a good system back. Create the directory first, with the owner and mode its program expects.
#
# Recovery: the store's recovery key is manamesh `secrets/nixsurfer-store.yaml` (both YubiKeys +
# break-glass, no host key); `systemd-cryptsetup attach` asks for it when no enrolled key is
# present. The procedure is manamesh `docs/runbook-admin-station.md`.
{
  config,
  lib,
  pkgs,
  utils,
  ...
}:
let
  name = "nixsurfer-store";
  image = "/var/lib/${name}.img";
  mountPoint = "/var/lib/${name}";
  username = "daniel";
  home = "/home/${username}";

  # The mesh client declared in configuration.nix. Its unit name and state directory are read
  # from the option tree, never spelled here — one name, resolved once at eval.
  nbClient = config.services.netbird.clients.mesh;
  nbUnit = "${nbClient.service.name}.service";

  # plain-disk path → its directory inside the store. /etc/nixsurfer is deliberately NOT here:
  # it holds daniel-pw, the login hash PAM reads AT login, and the update engine's deploy keys —
  # both needed before the store can open, and the engine must keep working without it (ADR-0003).
  # The Nextcloud app password is not bound either; it moved INTO the store and configuration.nix
  # points the account at it (nixsurfer.credentialStore.mountPoint below).
  # KWallet joined 2026-10-29 (ADR-0028): the desktop client keeps its login there, and so does
  # Brave its cookie key — which, as on NixMain, a Brave started before the touch cannot read.
  walletDir = "${home}/.local/share/kwalletd";
  binds = {
    ${nbClient.dir.state} = "netbird-mesh";
    "${home}/.ssh" = "ssh";
    "${home}/.config/glab-cli" = "glab-cli";
    "${home}/.config/gh" = "gh";
    ${walletDir} = "kwalletd";
  };
  mountPoints = [ mountPoint ] ++ lib.attrNames binds;
  wants = [ nbUnit ]; # started with the store; nixsurfer-unlock reports any that did not
  mountUnits = map (p: "${utils.escapeSystemdPath p}.mount") mountPoints;
  cryptUnit = "systemd-cryptsetup@${utils.escapeSystemdPath name}.service";

  # The Nextcloud mounts read their app password from inside the store, so they cannot run before
  # it opens; so do the user units other modules name in nixsurfer.credentialStore.userUnits (the
  # desktop client, whose login is in KWallet). A ConditionPathIsMountPoint makes systemd SKIP them
  # at a keyless login (skipped, not failed — no red unit for an ordinary tablet boot);
  # nixsurfer-unlock starts them after opening.
  ncAccounts = lib.optionals config.services.nextcloudOndemand.enable
    (lib.attrNames config.services.nextcloudOndemand.accounts);
  # Two dialects of the same name: the option tree keys on the BARE unit name and appends
  # .service itself, while systemctl wants the suffix. Resolved once, here.
  ncNames = lib.concatMap (a: [ "nextcloud-mount-${a}" "nextcloud-progress-${a}" ]) ncAccounts
    ++ config.nixsurfer.credentialStore.userUnits;
  ncUnits = map (u: "${u}.service") ncNames;

  # The names the unlock needs are handed over here, resolved once at eval — never spelled in the .py.
  unlock =
    let
      py = pkgs.writers.writePython3Bin "nixsurfer-unlock" {
        libraries = [ pkgs.python3Packages.rich ];
        flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];
      } (builtins.readFile ./nixsurfer-unlock.py);
    in
    pkgs.symlinkJoin {
      name = "nixsurfer-unlock";
      paths = [ py ];
      nativeBuildInputs = [ pkgs.makeWrapper ];
      postBuild = ''
        wrapProgram $out/bin/nixsurfer-unlock \
          --prefix PATH : ${lib.makeBinPath [ pkgs.systemd pkgs.libfido2 pkgs.e2fsprogs pkgs.coreutils ]} \
          --set NIXSURFER_STORE_TARGET ${name}.target \
          --set NIXSURFER_STORE_CRYPT_UNIT ${lib.escapeShellArg cryptUnit} \
          --set NIXSURFER_STORE_MOUNTPOINTS ${lib.escapeShellArg (lib.concatStringsSep ":" mountPoints)} \
          --set NIXSURFER_STORE_WANTS ${lib.escapeShellArg (lib.concatStringsSep ":" wants)} \
          --set NIXSURFER_STORE_USER_UNITS ${lib.escapeShellArg (lib.concatStringsSep ":" ncUnits)} \
          --set NIXSURFER_STORE_WALLET_DIR ${lib.escapeShellArg walletDir}
      '';
    };
in
{
  # Read-only so other modules can point a path INTO the store without spelling it again.
  options.nixsurfer.credentialStore.mountPoint = lib.mkOption {
    type = lib.types.str;
    readOnly = true;
    default = mountPoint;
    description = "Where the credential store mounts once opened (ADR-0022). Read-only.";
  };
  options.nixsurfer.credentialStore.userUnits = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [ ];
    description = ''
      User units (bare names) that need what the store holds: skipped at a keyless login, started
      by nixsurfer-unlock once the store is open (ADR-0028).
    '';
  };

  config = {
    environment.etc.crypttab.text = ''
      ${name} ${image} - fido2-device=auto,headless=true,noauto
    '';

    fileSystems = {
      ${mountPoint} = {
        device = "/dev/mapper/${name}";
        fsType = "ext4";
        options = [ "noauto" "nosuid" "nodev" "noexec" ];
      };
    }
    // lib.mapAttrs (_: sub: {
      device = "${mountPoint}/${sub}";
      fsType = "none";
      options = [ "bind" "noauto" ];
      depends = [ mountPoint ];
    }) binds;

    systemd.targets.${name} = {
      description = "nixsurfer credential store, open";
      requires = mountUnits;
      after = mountUnits;
      inherit wants;
    };

    # No mesh before the touch (ADR-0022 §5). autoStart stays true in configuration.nix — it only
    # controls DisableAutoConnect, so the daemon still connects once something starts it.
    systemd.services.${nbClient.service.name} = {
      wantedBy = lib.mkForce [ ];
      unitConfig.RequiresMountsFor = [ nbClient.dir.state ];
    };

    systemd.user.services = lib.genAttrs ncNames (_: {
      unitConfig.ConditionPathIsMountPoint = mountPoint;
    });

    # Opening the store asks for no password: daniel may START exactly this target, nothing else.
    security.polkit.extraConfig = ''
      polkit.addRule(function(action, subject) {
        if (action.id == "org.freedesktop.systemd1.manage-units" &&
            action.lookup("unit") == "${name}.target" &&
            action.lookup("verb") == "start" &&
            subject.user == "${username}") {
          return polkit.Result.YES;
        }
      });
    '';

    # /tmp is where sops writes decrypted secrets and where agent sessions scratch, so it must not
    # survive on the disk (ADR-0022 §6). boot.tmp.useTmpfs ALONE does not mount it early — NixOS
    # drops upstream's local-fs.target.wants/tmp.mount link — so the wantedBy line is load-bearing
    # (measured on NixMain, zaneyos ADR-0006).
    boot.tmp.useTmpfs = true;
    systemd.units."tmp.mount".wantedBy = [ "local-fs.target" ];

    # …but nix build scratch must NOT follow it onto a 3.8 GiB tmpfs: with the store closed there
    # is no mesh, so no estate nix cache (ADR-0020), and the Surface kernel compiles locally
    # (ADR-0005). Build scratch is not a credential — it belongs on the disk.
    #
    # ⚠ NOT /var/tmp itself. An explicitly-set build-dir is validated, and the check walks
    # ANCESTORS: /var/tmp is 1777, so /var/tmp AND everything under it are refused with
    # `Path "/var/tmp" is world-writable or a symlink`. The first cut set /var/tmp here and
    # broke every build that had to run a builder, on both the daemon and root's in-process
    # store. Measured 2026-09-20, holding one variable at a time: /var/tmp at 0755 builds,
    # at 1777 does not; /var/tmp/nix-build is refused naming its parent; /var/lib/nix-build
    # works. It has to live in nix.conf (not TMPDIR on the daemon) because root bypasses the
    # daemon entirely — and root is who the update engine builds as.
    systemd.tmpfiles.rules = [ "d /var/lib/nix-build 0755 root root - -" ];
    nix.settings.build-dir = "/var/lib/nix-build";
    # nixsurfer-unlock runs first in the login terminal (modules/update-engine.nix preLaunch).
    environment.systemPackages = [ unlock ];
    system.build.nixsurferUnlock = unlock; # built by a flake check: a broken unlock keeps the store shut
    nixsurfer.updateEngine.preLaunch = "${unlock}/bin/nixsurfer-unlock";
  };
}
