cmake_minimum_required(VERSION 3.21)
project(IPTVPlayer VERSION 3.0.2 LANGUAGES CXX RC)

# Qt under the LGPL: linked dynamically so users can replace it. libmpv is loaded at runtime.
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

option(IPTV_ASAN "Build with AddressSanitizer (tests only, never shipped)" OFF)

find_package(Qt6 6.11.1 EXACT REQUIRED COMPONENTS Core Gui Widgets OpenGL OpenGLWidgets Svg Network Test)

add_library(iptv_warnings INTERFACE)
target_compile_definitions(iptv_warnings INTERFACE
    NOMINMAX WIN32_LEAN_AND_MEAN UNICODE _UNICODE
    QT_NO_CAST_FROM_ASCII QT_NO_CAST_TO_ASCII
    IPTV_VERSION="${PROJECT_VERSION}")
target_compile_options(iptv_warnings INTERFACE /utf-8 /W4 /WX /permissive- /Zc:__cplusplus /EHsc)
if(IPTV_ASAN)
    target_compile_options(iptv_warnings INTERFACE /fsanitize=address /Zi)
    target_link_options(iptv_warnings INTERFACE /INCREMENTAL:NO /DEBUG)
endif()

# --- what no window needs: config, the provider client, background work, logging ---
add_library(iptv_core STATIC
    src/appclock.cpp
    src/config.cpp
    src/crash_handler.cpp
    src/expiry.cpp
    src/jsonutil.cpp
    src/logging.cpp
    src/perf_trace.cpp
    src/ui/image_cache.cpp
    src/ui/textfmt.cpp
    src/updater.cpp
    src/ui/workers.cpp
    src/xtream/client.cpp
    src/xtream/http.cpp
    src/xtream/redact.cpp)
target_include_directories(iptv_core PUBLIC src)
target_include_directories(iptv_core SYSTEM PRIVATE third_party/tomlplusplus)
target_link_libraries(iptv_core PUBLIC iptv_warnings Qt6::Core Qt6::Gui Qt6::Widgets crypt32 winhttp ws2_32)

# --- libmpv: headers only here, the functions are resolved at runtime ---
add_library(iptv_player STATIC
    src/player/controller.cpp
    src/player/gl_widget.cpp
    src/player/mpv_api.cpp
    src/player/mpv_client.cpp
    src/player/watchdog.cpp)
target_include_directories(iptv_player PUBLIC third_party/mpv)
target_link_libraries(iptv_player PUBLIC iptv_core Qt6::OpenGL Qt6::OpenGLWidgets)

# --- the windows ---
add_library(iptv_ui STATIC
    src/ui/ambient.cpp
    src/ui/channel_delegate.cpp
    src/ui/dialogs.cpp
    src/ui/epg_guide.cpp
    src/ui/home_page.cpp
    src/ui/icons.cpp
    src/ui/live_browser.cpp
    src/ui/multi_screen.cpp
    src/ui/login.cpp
    src/ui/main_window.cpp
    src/ui/menus.cpp
    src/ui/motion.cpp
    src/ui/poster_art.cpp
    src/startup.cpp
    src/ui/svg_icons.cpp
    src/ui/theme.cpp
    src/ui/titlebar.cpp
    src/ui/update_dialog.cpp
    src/ui/video_container.cpp
    src/ui/widgets.cpp)
target_link_libraries(iptv_ui PUBLIC iptv_player Qt6::Svg dwmapi)

add_executable(IPTVPlayer WIN32 src/main.cpp src/app.rc)
target_link_libraries(IPTVPlayer PRIVATE iptv_ui gdi32 user32 shell32 ole32)
set_property(TARGET IPTVPlayer PROPERTY INTERPROCEDURAL_OPTIMIZATION_RELEASE ON)

# --- never shipped ---
enable_testing()
add_executable(iptv_tests
    tests/compat_modes.cpp
    tests/test_client.cpp
    tests/test_config.cpp
    tests/test_crash_handler.cpp
    tests/test_home.cpp
    tests/test_logging.cpp
    tests/test_ui.cpp
    tests/test_updater.cpp
    tests/test_watchdog.cpp
    tests/test_workers_cache.cpp
    tests/tests_main.cpp)
# Network is the tests' stand-in server only: the app doesn't link it.
target_link_libraries(iptv_tests PRIVATE iptv_ui Qt6::Network Qt6::Test)
target_compile_definitions(iptv_tests PRIVATE IPTV_TEST_FIXTURES="${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures"
    IPTV_FAKE_INSTALLER="$<TARGET_FILE:fake_installer>")
add_executable(fake_installer WIN32 tests/fake_installer.cpp)
target_link_libraries(fake_installer PRIVATE iptv_warnings)
target_link_options(fake_installer PRIVATE /ENTRY:wWinMainCRTStartup)
add_dependencies(iptv_tests fake_installer)
add_test(NAME iptv_tests COMMAND iptv_tests)

add_executable(iptv_bench bench/bench_main.cpp bench/bench_compare.cpp bench/bench_player.cpp bench/bench_scroll.cpp bench/bench_shots.cpp bench/bench_signin.cpp bench/bench_demo.cpp bench/bench_profiles.cpp)
target_link_libraries(iptv_bench PRIVATE iptv_ui)
