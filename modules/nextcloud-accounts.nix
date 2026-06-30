# modules/nextcloud-accounts.nix — resolve `nixsurfer.nextcloud.accounts` into a list with every
# per-account path/port derived ONCE, so the mount/progress services (nextcloud-mount.nix) and the
# thumbnail routing table (nextcloud-filemanager.nix) share a single source of truth. attrNames is
# sorted, so the rc ports are stable (first account = rcPortBase, then +1, …). Pure fn of { lib, cfg }.
{ lib, cfg }:

lib.imap0 (i: name:
  let a = cfg.accounts.${name}; in {
    inherit name;
    inherit (a) username mountName passwordFile;
    rcAddr = "127.0.0.1:${toString (cfg.rcPortBase + i)}";
    davUrl = "${cfg.serverUrl}/remote.php/dav/files/${a.username}/";
    mountPath = "/home/${cfg.user}/${a.mountName}";
  }) (lib.attrNames cfg.accounts)
