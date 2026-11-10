# modules/obsidian-vault.nix — Obsidian in vault sessions, as on NixMain (ADR-0028; zaneyos ADR 0010):
# a vault picked in the launcher is synced before it opens and committed when Obsidian closes.
#
# The vaults reach this machine as they reach NixMain, Nextcloud and git in tandem. Nextcloud's
# desktop client keeps their files — one connection, the account's root to ~/NCRepoSync, with what
# it brings chosen in its window (Daniel, 2026-10-29: "lets keep it", "root is fine") — and each
# vault has a .git of its own that never syncs, built by `nc-repo-sync --attach` from the origin
# its marker names. nc-repo-sync commits and pushes; obsidian-vault runs the sessions.
#
# nc-repo-sync.py and obsidian-vault.py are COPIES of NixMain's (zaneyos modules/home/), by
# Daniel's call (ADR-0028): both machines commit the same vault repos under the same rules, so a
# fix made here may be needed there too, and a fix made there may be needed here — change both,
# never one. They differ only in their machine block and in the comments naming each machine's
# tools; each says so at its top, with the diff that shows it.
#
# The client's login lives in KWallet, and KWallet in the credential store (credential-store.nix),
# so the client starts only once the store is open: nixsurfer-unlock starts it, like the mount.
{ config, lib, pkgs, ... }:
let
  username = "daniel";
  # Where the client's connection puts the server's /repositories: the server's own paths below it,
  # as on NixMain (zaneyos ADR 0010: "their ending paths are identical"). Spelled here once; the
  # programs get it through their wrappers. The client chose the folder, so it must match its window.
  tree = "/home/${username}/NCRepoSync/repositories";
  storeMount = config.nixsurfer.credentialStore.mountPoint;
  # The Obsidian the session runs, and whose build its code cache is kept for: the system's.
  obsidian = "/run/current-system/sw/bin/obsidian";

  py = name: deps: env:
    let
      bin = pkgs.writers.writePython3Bin name {
        libraries = [ pkgs.python3Packages.rich ];
        flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];
      } (builtins.readFile (./. + "/${name}.py"));
    in
    pkgs.symlinkJoin {
      inherit name;
      paths = [ bin ];
      nativeBuildInputs = [ pkgs.makeWrapper ];
      postBuild = ''
        wrapProgram $out/bin/${name} --prefix PATH : ${lib.makeBinPath deps} ${env}
      '';
    };

  # /home is the tree's mount, always there: the gate NixMain keeps for its Nextcloud disk.
  ncRepoSync = py "nc-repo-sync"
    (with pkgs; [ git git-lfs dbus util-linux curl procps coreutils libnotify ])
    "--set NC_REPO_SYNC_TREE ${tree} --set NC_REPO_SYNC_MOUNT /home";
  # obsidian-cli, nc-repo-sync and vault-sync resolve from PATH on purpose, as on NixMain:
  # obsidian-cli has to be the client of the system's Obsidian, the one the session runs.
  obsidianVault = py "obsidian-vault" (with pkgs; [ git kitty procps libnotify ]) "";

  # A vault's launcher entry runs this: one visible terminal for the sync.
  obsidianVaultStart = pkgs.writeShellScriptBin "obsidian-vault-start" ''
    exec ${pkgs.kitty}/bin/kitty \
      --title "Obsidian vault" \
      --override window_padding_width=20 \
      -e ${obsidianVault}/bin/obsidian-vault open "$@"
  '';

  # obsidian-vault's SYNC here — what SUPER+X's steps are on NixMain. The credential store if it
  # is closed (one touch; nixsurfer-unlock's exit is passed on: 2 no key, so nothing ran, 1
  # refused; 10 is open with a note on screen, and the sync goes on), a .git for any vault folder
  # that came without one, the sync of the vaults named, the launcher entries. The window is held
  # on a failure, as NixMain's orchestrator holds it.
  vaultSync = pkgs.writeShellApplication {
    name = "vault-sync";
    runtimeInputs = [ pkgs.util-linux ];
    text = ''
      hold() { if [ -t 0 ]; then read -r -p "   Press Enter to close…" _ || true; fi; }
      if ! mountpoint -q ${storeMount}; then
        rc=0
        nixsurfer-unlock || rc=$?
        if [ "$rc" -ne 0 ] && [ "$rc" -ne 10 ]; then hold; exit "$rc"; fi
      fi
      ${ncRepoSync}/bin/nc-repo-sync --attach || true # a failed attach notifies; its vault waits
      rc=0
      ${ncRepoSync}/bin/nc-repo-sync "$@" || rc=$?
      ${obsidianVault}/bin/obsidian-vault entries >/dev/null || true
      if [ "$rc" -ne 0 ]; then hold; fi
      exit "$rc"
    '';
  };

  # Plain Obsidian and obsidian:// links go through the session too, so no Obsidian runs outside
  # one. The entry takes the ID of the package's own and replaces it (hiPrio). A plain start
  # picks no vault, so what it opens is not committed at close.
  obsidianEntry = lib.hiPrio (pkgs.makeDesktopItem {
    name = "obsidian";
    desktopName = "Obsidian";
    comment = "Knowledge base — a vault opened from its Vault entry is committed when Obsidian closes";
    exec = "obsidian-vault launch %u";
    icon = "obsidian";
    categories = [ "Office" ];
    mimeTypes = [ "x-scheme-handler/obsidian" ];
  });

  # The client writes an autostart entry of its own while its "Launch on system startup" is on —
  # from its first run, by default — and that would start it at login, before the store holds its
  # login. Both names it has used are owned here, hidden; a link into the store cannot be written
  # over (NixMain owns the same path, found on there 2026-09-16).
  hiddenAutostart = pkgs.writeText "nextcloud-autostart-hidden.desktop" ''
    [Desktop Entry]
    Type=Application
    Name=Nextcloud
    Hidden=true
  '';

  # The client's own exclude list plus .git: a vault's .git belongs to this machine and never
  # syncs. NixMain keeps that rule in a file in its synced tree; here it is declared.
  syncExclude = pkgs.writeText "sync-exclude.lst" ''
    # This file contains fixed global exclude patterns

    *~
    ~$*
    .~lock.*
    ~*.tmp
    ]*.~*
    ]Icon\r*
    ].DS_Store
    ].ds_store
    *.textClipping
    ._*
    ]Thumbs.db
    ]photothumb.db
    System Volume Information

    .*.sw?
    .*.*sw?

    ].TemporaryItems
    ].Trashes
    ].DocumentRevisions-V100
    ].Trash-*
    .fseventd
    .apdisk
    .Spotlight-V100

    .directory

    *.part
    *.filepart
    *.crdownload

    *.kate-swp
    *.gnucash.tmp-*

    .synkron.*
    .sync.ffs_db
    .symform
    .symform-store
    .fuse_hidden*
    *.unison
    .nfs*

    # (default) metadata files created by Syncthing
    .stfolder
    .stignore
    .stversions

    My Saved Places.


    *.sb-*

    # a vault's git, which is this machine's alone (ADR-0028)
    .git/
  '';
in
{
  environment.systemPackages = [
    pkgs.obsidian
    pkgs.nextcloud-client
    ncRepoSync
    obsidianVault
    obsidianVaultStart
    vaultSync
    obsidianEntry
  ];
  xdg.mime.defaultApplications."x-scheme-handler/obsidian" = "obsidian.desktop";

  systemd.user.tmpfiles.users.${username}.rules = [
    "d ${tree} 0755 - - - -"
    "L+ %h/.config/autostart/Nextcloud.desktop - - - - ${hiddenAutostart}"
    "L+ %h/.config/autostart/com.nextcloud.desktopclient.nextcloud.desktop - - - - ${hiddenAutostart}"
    "L+ %h/.config/Nextcloud/sync-exclude.lst - - - - ${syncExclude}"
  ];

  # The desktop client. Its login is in KWallet, inside the store, so it starts with the store:
  # nixsurfer-unlock starts it (credential-store.nix), and at a keyless login it is skipped.
  systemd.user.services.nextcloud-client = {
    description = "Nextcloud desktop client — the vaults' files (ADR-0028)";
    partOf = [ "graphical-session.target" ];
    after = [ "graphical-session.target" ];
    serviceConfig = {
      ExecStart = "${pkgs.nextcloud-client}/bin/nextcloud --background";
      Restart = "on-failure";
      RestartSec = "10s";
    };
  };

  # With the store open: a .git for each vault folder the client brought without one (it waits
  # for the client to be idle, so a folder still arriving is never read as deletions), then the
  # launcher entries. Started by nixsurfer-unlock without waiting: a first attach can be gigabytes.
  systemd.user.services.obsidian-vault-attach = {
    description = "Attach the vault folders Nextcloud brought, and write their launcher entries (ADR-0028)";
    after = [ "nextcloud-client.service" ];
    path = [ "/run/current-system/sw" ];
    serviceConfig = {
      Type = "exec";
      ExecStart = "${ncRepoSync}/bin/nc-repo-sync --attach";
      ExecStopPost = "${obsidianVault}/bin/obsidian-vault entries";
    };
  };

  nixsurfer.credentialStore.userUnits = [ "nextcloud-client" "obsidian-vault-attach" ];

  # The programs, for the flake check that builds them (flake8 and shellcheck run at build time):
  # a broken copy fails the PR gate instead of the device.
  system.build.obsidianVault = pkgs.symlinkJoin {
    name = "obsidian-vault-programs";
    paths = [ ncRepoSync obsidianVault obsidianVaultStart vaultSync ];
  };

  # The session. Obsidian runs only here, so whatever ends it — the last window closed, a crash, a
  # kill — runs the commit (ExecStopPost). obsidian-vault writes start.env, the URI Obsidian starts
  # with, before it starts the unit; an empty URI starts Obsidian as it is. A switch does not
  # restart a running user unit, so a session survives an update. 30 min bounds a commit window
  # that stays open on a failure. PATH: the commit window's kitty runs obsidian-vault by name.
  # ExecStartPre: Obsidian's code cache goes when the Obsidian above is another build than the one
  # that compiled it — on NixMain, Electron 43.7.11's ran under 43.8.3 and drew a grey window
  # (ADR-0028, revision of 2026-11-04). A clear that fails refuses the start and says why.
  systemd.user.services.obsidian-session = {
    description = "Obsidian, as a vault session (obsidian-vault, ADR-0028)";
    partOf = [ "graphical-session.target" ];
    after = [ "graphical-session.target" ];
    path = [ "/run/current-system/sw" ];
    serviceConfig = {
      EnvironmentFile = "%t/obsidian-vault/start.env";
      ExecStartPre = "${obsidianVault}/bin/obsidian-vault code-cache ${obsidian}";
      ExecStart = "${obsidian} $OBSIDIAN_URI";
      ExecStopPost = "${obsidianVault}/bin/obsidian-vault close";
      TimeoutStopSec = "30min";
    };
  };
}
