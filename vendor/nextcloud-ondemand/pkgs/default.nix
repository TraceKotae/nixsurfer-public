# The programs, as functions of the HOST's pkgs: the KIO plugin has to link the very KF6/Qt6 the
# session runs, so nothing here pins a package set of its own.
{ pkgs, lib ? pkgs.lib }:

let
  # writers.writePython3Bin runs flake8; these are style rules the scripts do not follow.
  flakeIgnore = [ "E501" "E121" "E123" "E126" "E226" "E24" "E704" "W503" "W504" ];
in
rec {
  # The progress-dialog watcher (stdlib only; zenity comes from the unit's PATH).
  progress = pkgs.writers.writePython3Bin "nc-ondemand-progress" { inherit flakeIgnore; }
    (builtins.readFile ./progress.py);

  # The helper the KIO plugin execs. `table` is the list of accounts it routes by, passed as a JSON
  # file by store path: it names where each app password lives, never the password.
  thumbnailerUnwrapped = pkgs.writers.writePython3Bin "nc-ondemand-thumbnailer" {
    inherit flakeIgnore;
    libraries = [ pkgs.python3Packages.pillow ];
  } (builtins.readFile ./thumbnailer.py);

  mkTable = table: pkgs.writeText "nc-ondemand-accounts.json" (builtins.toJSON table);

  mkThumbnailer = table: pkgs.symlinkJoin {
    name = "nc-ondemand-thumbnailer";
    paths = [ thumbnailerUnwrapped ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      wrapProgram $out/bin/nc-ondemand-thumbnailer \
        --set NC_ACCOUNTS_FILE ${mkTable table} \
        --set NC_GDKPIXBUF ${pkgs.gdk-pixbuf}/bin/gdk-pixbuf-thumbnailer \
        --set NC_FFMPEGTHUMB ${pkgs.ffmpegthumbnailer}/bin/ffmpegthumbnailer
    '';
  };

  # The KIO::ThumbnailCreator plugin plus nc-ondemand-probe. Without a helper it is the compile test.
  mkKioPlugin = thumbnailer: pkgs.kdePackages.callPackage ./kio-thumbnail/package.nix {
    thumbnailerPath = "${thumbnailer}/bin/nc-ondemand-thumbnailer";
  };
  kioPluginCompileTest = pkgs.kdePackages.callPackage ./kio-thumbnail/package.nix { };

  # Every exit of the helper taken once against a fake server, and the progress watcher held to its
  # rules (tests/test_scripts.py). A machine's config repo runs this in its own CI too, so a nixpkgs
  # bump there is tested with the Python and Pillow it would bring.
  scriptTests = pkgs.runCommand "nc-ondemand-script-tests" {
    nativeBuildInputs = [ (pkgs.python3.withPackages (p: [ p.pillow ])) ];
    THUMBNAILER = "${thumbnailerUnwrapped}/bin/nc-ondemand-thumbnailer";
    PROGRESS = "${./progress.py}";
  } ''
    python3 ${../tests/test_scripts.py}
    touch $out
  '';

  # A data directory holding nothing but the "*.png means image/png" override, with its own
  # generated database. It must stay out of systemPackages: merged into the system's directory the
  # override does nothing (see mime/nc-ondemand.xml).
  mimeOverride = pkgs.runCommand "nc-ondemand-mime" { nativeBuildInputs = [ pkgs.shared-mime-info ]; } ''
    mkdir -p $out/share/mime/packages
    cp ${./mime/nc-ondemand.xml} $out/share/mime/packages/nc-ondemand.xml
    update-mime-database $out/share/mime
    grep -qx '0:image/apng:__NOGLOBS__' $out/share/mime/globs2
  '';

  # nc-ondemand-selftest: asks the running pieces for their own state (selftest.py).
  mkSelftest = { table, kioPlugin, thumbnailer, previewPlugins }: let
    py = pkgs.writers.writePython3Bin "nc-ondemand-selftest" { inherit flakeIgnore; }
      (builtins.readFile ./selftest.py);
  in pkgs.symlinkJoin {
    name = "nc-ondemand-selftest";
    paths = [ py ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      wrapProgram $out/bin/nc-ondemand-selftest \
        --set NC_ACCOUNTS_FILE ${mkTable table} \
        --set NC_PROBE ${kioPlugin}/bin/nc-ondemand-probe \
        --set NC_THUMBNAILER ${thumbnailer}/bin/nc-ondemand-thumbnailer \
        --set NC_EXPECT_PLUGINS ${lib.escapeShellArg (lib.concatStringsSep "," previewPlugins)}
    '';
  };
}
