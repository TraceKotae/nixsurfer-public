# Builds ncondemandthumbnail.so, a KIO::ThumbnailCreator plugin installed into the kf6/thumbcreator
# namespace, and nc-ondemand-probe, the small tool the self-test asks Qt and KDE through.
cmake_minimum_required(VERSION 3.16)
project(nc-ondemand-kio-thumbnail VERSION 2.0)

set(QT_MIN_VERSION "6.5.0")
set(KF_MIN_VERSION "6.0.0")

find_package(ECM ${KF_MIN_VERSION} REQUIRED NO_MODULE)
set(CMAKE_MODULE_PATH ${ECM_MODULE_PATH})
include(KDEInstallDirs)
include(KDECMakeSettings)
include(KDECompilerSettings NO_POLICY_SCOPE)

find_package(Qt6 ${QT_MIN_VERSION} REQUIRED COMPONENTS Core Gui)
# KIO gives KF6::KIOGui (the ThumbnailCreator interface); CoreAddons gives kcoreaddons_add_plugin,
# KFileSystemType and KPluginMetaData; Config reads dolphinrc for the probe.
find_package(KF6 ${KF_MIN_VERSION} REQUIRED COMPONENTS KIO CoreAddons Config)

kcoreaddons_add_plugin(ncondemandthumbnail
    SOURCES ncondemandthumbnail.cpp
    INSTALL_NAMESPACE "kf6/thumbcreator")
target_link_libraries(ncondemandthumbnail PRIVATE KF6::KIOGui Qt6::Gui)

add_executable(nc-ondemand-probe probe.cpp)
target_link_libraries(nc-ondemand-probe PRIVATE Qt6::Core KF6::CoreAddons KF6::ConfigCore)
install(TARGETS nc-ondemand-probe ${KDE_INSTALL_TARGETS_DEFAULT_ARGS})
