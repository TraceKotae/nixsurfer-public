# The no-download Nextcloud KIO::ThumbnailCreator plugin (see nixsurferncthumbnail.cpp, ADR-0014).
# Parameterised so it builds two ways:
#   • modules/nextcloud-filemanager.nix passes the real wrapped-thumbnailer store path (runtime use);
#   • flake.nix's `checks` output builds it with the default placeholder — the C++ compile is identical
#     regardless of the substituted path, so `nix flake check` compile-tests it against the current KF6
#     on every nixpkgs bump (ADR-0015).
{ stdenv
, cmake
, extra-cmake-modules
, kio
, qtbase
, thumbnailerPath ? "/nonexistent/nixsurfer-nc-thumbnailer"
}:

stdenv.mkDerivation {
  pname = "nixsurfer-nc-kio-thumbnail";
  version = "1";
  src = ./.;

  nativeBuildInputs = [ cmake extra-cmake-modules ];
  buildInputs = [ kio qtbase ];
  dontWrapQtApps = true; # a plugin .so, no executable to wrap

  postPatch = ''
    substituteInPlace nixsurferncthumbnail.cpp \
      --replace-fail '@THUMBNAILER@' '${thumbnailerPath}'
  '';
}
