cmake_minimum_required(VERSION 3.22)
project(kwin-autoscroll LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(QT_MAJOR_VERSION 6)
set(QT_DEFAULT_MAJOR_VERSION 6)

find_package(ECM REQUIRED NO_MODULE)
list(APPEND CMAKE_MODULE_PATH ${ECM_MODULE_PATH})
include(KDEInstallDirs)
include(KDECMakeSettings)
set(CMAKE_LIBRARY_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)

find_package(Qt6 REQUIRED COMPONENTS Core Gui Widgets Quick DBus)
find_package(KF6 REQUIRED COMPONENTS CoreAddons Config)
find_package(KWin REQUIRED)

kcoreaddons_add_plugin(kwin_autoscroll INSTALL_NAMESPACE "kwin/plugins")
target_sources(kwin_autoscroll PRIVATE main.cpp autoscroll.cpp indicator.cpp)
target_link_libraries(kwin_autoscroll PRIVATE KWin::kwin Qt6::Gui KF6::ConfigCore)

# Settings window
add_executable(kwin-autoscroll-settings settings.cpp)
target_link_libraries(kwin-autoscroll-settings PRIVATE Qt6::Widgets Qt6::DBus KF6::ConfigCore)
install(TARGETS kwin-autoscroll-settings DESTINATION ${KDE_INSTALL_BINDIR})
install(FILES kwin-autoscroll-settings.desktop DESTINATION ${KDE_INSTALL_APPDIR})
install(FILES kwin-autoscroll-settings.svg DESTINATION ${KDE_INSTALL_ICONDIR}/hicolor/scalable/apps)
