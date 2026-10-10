# The no-download KIO::ThumbnailCreator plugin and nc-ondemand-probe (see ncondemandthumbnail.cpp).
# Built through kdePackages.callPackage so it links the SAME KF6/Qt6 as the session; a plugin built
# against another Qt silently does not load.
#
# `thumbnailerPath` is the wrapped helper the plugin execs. The default is a placeholder: the C++
# compiles the same whatever the path, which is what the flake's check builds on every nixpkgs bump.
{ stdenv
, cmake
, extra-cmake-modules
, kio
, kcoreaddons
, kconfig
, qtbase
, thumbnailerPath ? "/nonexistent/nc-ondemand-thumbnailer"
}:

stdenv.mkDerivation {
  pname = "nc-ondemand-kio-thumbnail";
  version = "2";
  src = ./.;

  nativeBuildInputs = [ cmake extra-cmake-modules ];
  buildInputs = [ kio kcoreaddons kconfig qtbase ];
  dontWrapQtApps = true; # a plugin and a console tool; neither wants a GUI wrapper's environment

  postPatch = ''
    substituteInPlace ncondemandthumbnail.cpp \
      --replace-fail '@THUMBNAILER@' '${thumbnailerPath}'
  '';
}
