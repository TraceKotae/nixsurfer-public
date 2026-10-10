# modules/nextcloud-filemanager.nix — Dolphin as the fleet file manager.
#
# The on-demand Nextcloud mount, its no-download thumbnails and the settings that keep KDE from
# reading files there come from the shared nextcloud-ondemand repo (ADR-0026; the account is declared
# in configuration.nix). What is left here is this machine's own: which programs open what, and how
# wide the thumbnail-plugin allowlist is laid.
{ config, lib, pkgs, ... }:

let
  cfg = config.services.nextcloudOndemand;
in {
  config = lib.mkIf (cfg.enable && cfg.thumbnails.enable) {
    # Dolphin is the file manager. Okular is the native (touch-friendly) PDF viewer, set as the
    # application/pdf handler below.
    environment.systemPackages = [
      pkgs.kdePackages.dolphin
      pkgs.kdePackages.okular
    ];

    # The allowlist ([PreviewSettings] Plugins, immutable) goes into /etc/xdg/kdeglobals as well as
    # /etc/xdg/dolphinrc (ADR-0019). KIO resolves that list PER APPLICATION: Dolphin and the KDE file
    # dialog read dolphinrc; a program that asks for previews without a list of its own falls back to
    # its own rc and then to kdeglobals, the layer every KConfig lookup ends in. A program that hands
    # KIO an explicit list (Gwenview does) is reached by neither file.
    #
    # Do NOT widen the list. It cannot be scoped to a path, Nextcloud only previews images and videos,
    # and KDE's own image, video, document and e-book plugins read the WHOLE file — a download on the
    # mount. Local documents show generic icons; that is the price.
    #
    # What the list does NOT do, contrary to ADR-0019's account of it: stop KDE from reading the head
    # of a file to learn its type. That is what touched the split archives in 2025, and the shared
    # module closes it by other means (ADR-0026).
    services.nextcloudOndemand.thumbnails.allowlist.kdeglobals = true;

    # Open folders in Dolphin and PDFs in Okular (was Brave under GNOME — Okular is native and better on
    # touch). The update engine's terminal is kitty, not a file manager, so nothing depends on a
    # particular FM here.
    xdg.mime.defaultApplications = {
      "inode/directory" = "org.kde.dolphin.desktop";
      "application/pdf" = "org.kde.okular.desktop";
    };
  };
}
