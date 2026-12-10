@echo off
rem Builds with Visual Studio 2022's compiler, CMake and Ninja, after tools\fetch_deps.py.
rem   build.bat           Release build in build\
rem   build.bat asan      AddressSanitizer build of the tests and benches in build-asan\
setlocal
cd /d "%~dp0"
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
for /f "usebackq tokens=*" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSROOT=%%i"
call "%VSROOT%\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
set "QT=%~dp0deps\qt\6.11.1\msvc2022_64"
if /i "%~1"=="asan" (
    cmake -S . -B build-asan -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo -DIPTV_ASAN=ON "-DCMAKE_PREFIX_PATH=%QT%" || exit /b 1
    cmake --build build-asan --target iptv_tests iptv_bench || exit /b 1
) else (
    cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release "-DCMAKE_PREFIX_PATH=%QT%" || exit /b 1
    cmake --build build || exit /b 1
)
