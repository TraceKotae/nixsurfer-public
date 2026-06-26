# Builds nixsurferncthumbnail.so — a KIO::ThumbnailCreator plugin installed into the
# kf6/thumbcreator namespace so a Plasma 6 session discovers it on QT_PLUGIN_PATH. See ADR-0014 and
# modules/nextcloud-filemanager.nix (which packages this with kdePackages.callPackage for ABI match).
cmake_minimum_required(VERSION 3.16)
project(nixsurfer-nc-thumbnail VERSION 1.0)

set(QT_MIN_VERSION "6.5.0")
set(KF_MIN_VERSION "6.0.0")

find_package(ECM ${KF_MIN_VERSION} REQUIRED NO_MODULE)
set(CMAKE_MODULE_PATH ${ECM_MODULE_PATH})
include(KDEInstallDirs)
include(KDECMakeSettings)
include(KDECompilerSettings NO_POLICY_SCOPE)

find_package(Qt6 ${QT_MIN_VERSION} REQUIRED COMPONENTS Core Gui)
# KIO gives us KF6::KIOGui (the ThumbnailCreator interface); CoreAddons gives kcoreaddons_add_plugin.
find_package(KF6 ${KF_MIN_VERSION} REQUIRED COMPONENTS KIO CoreAddons)

kcoreaddons_add_plugin(nixsurferncthumbnail
    SOURCES nixsurferncthumbnail.cpp
    INSTALL_NAMESPACE "kf6/thumbcreator")

target_link_libraries(nixsurferncthumbnail PRIVATE KF6::KIOGui Qt6::Gui)
