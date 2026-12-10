// What the updater's tests download and start instead of a real installer: it notes its command line and working folder, and ends.
// A windowed program with no dependencies on Qt, so a copy runs from any folder and shows nothing.

#include <windows.h>

#include <string>

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int)
{
    wchar_t path[32768];
    if (!GetEnvironmentVariableW(L"IPTV_FAKE_INSTALLER_OUT", path, 32768))
        return 1;
    wchar_t folder[32768];
    GetCurrentDirectoryW(32768, folder);
    const std::wstring text = std::wstring(GetCommandLineW()) + L"\n" + folder + L"\n";
    const int bytes = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), static_cast<int>(text.size()), nullptr, 0, nullptr, nullptr);
    std::string utf8(static_cast<size_t>(bytes), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), static_cast<int>(text.size()), utf8.data(), bytes, nullptr, nullptr);
    HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE)
        return 2;
    DWORD written = 0;
    WriteFile(file, utf8.data(), static_cast<DWORD>(utf8.size()), &written, nullptr);
    CloseHandle(file);
    return 0;
}
