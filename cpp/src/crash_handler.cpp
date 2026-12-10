#include "crash_handler.h"

#include "logging.h"

#include <QDir>
#include <QFileInfo>

#include <windows.h>

#include <dbghelp.h>

#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <exception>
#include <thread>

namespace crash_handler {

namespace {

constexpr int kKeepDumps = 5;
wchar_t g_dir[MAX_PATH * 2] = {};
using MiniDumpWriteDumpFn = decltype(&MiniDumpWriteDump);
MiniDumpWriteDumpFn g_writeDump = nullptr;

void appendCrashLog(const char *what, DWORD code, const wchar_t *dumpPath)
{
    wchar_t path[MAX_PATH * 2];
    swprintf_s(path, L"%s\\crash.log", g_dir);
    HANDLE file = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_ALWAYS,
                              FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE)
        return;
    SYSTEMTIME t;
    GetLocalTime(&t);
    char line[MAX_PATH * 3];
    const int size = sprintf_s(line, "%04d-%02d-%02d %02d:%02d:%02d %s 0x%08lX, minidump: %ls\n", t.wYear, t.wMonth,
                               t.wDay, t.wHour, t.wMinute, t.wSecond, what, code, dumpPath ? dumpPath : L"(none)");
    if (size > 0) {
        DWORD written = 0;
        WriteFile(file, line, static_cast<DWORD>(size), &written, nullptr);
    }
    CloseHandle(file);
}

void writeCrashFiles(const char *what, DWORD code, EXCEPTION_POINTERS *pointers)
{
    wchar_t dumpPath[MAX_PATH * 2] = {};
    const wchar_t *written = nullptr;
    if (g_writeDump) {
        SYSTEMTIME t;
        GetLocalTime(&t);
        swprintf_s(dumpPath, L"%s\\crash-%04d%02d%02d-%02d%02d%02d-%lu.dmp", g_dir, t.wYear, t.wMonth, t.wDay, t.wHour,
                   t.wMinute, t.wSecond, GetCurrentProcessId());
        HANDLE file = CreateFileW(dumpPath, GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file != INVALID_HANDLE_VALUE) {
            MINIDUMP_EXCEPTION_INFORMATION info{};
            info.ThreadId = GetCurrentThreadId();
            info.ExceptionPointers = pointers;
            info.ClientPointers = FALSE;
            // No heap: stream URLs hold the login, and a dump must not carry credentials.
            const auto type = static_cast<MINIDUMP_TYPE>(MiniDumpWithThreadInfo | MiniDumpWithUnloadedModules);
            if (g_writeDump(GetCurrentProcess(), GetCurrentProcessId(), file, type, pointers ? &info : nullptr, nullptr,
                            nullptr))
                written = dumpPath;
            CloseHandle(file);
        }
    }
    appendCrashLog(what, code, written);
}

LONG WINAPI onUnhandled(EXCEPTION_POINTERS *pointers)
{
    writeCrashFiles("unhandled exception", pointers && pointers->ExceptionRecord ? pointers->ExceptionRecord->ExceptionCode : 0,
                    pointers);
    return EXCEPTION_EXECUTE_HANDLER;  // ends the process without Windows' error box
}

void onAbort(int)
{
    writeCrashFiles("abort", 0, nullptr);
    TerminateProcess(GetCurrentProcess(), 3);
}

void onTerminate()
{
    writeCrashFiles("std::terminate", 0, nullptr);
    TerminateProcess(GetCurrentProcess(), 3);
}

void removeOldDumps(const QString &dir)
{
    const QFileInfoList dumps = QDir(dir).entryInfoList({QStringLiteral("crash-*.dmp")}, QDir::Files, QDir::Time);
    for (qsizetype i = kKeepDumps; i < dumps.size(); ++i)
        QFile::remove(dumps[i].filePath());
}

}  // namespace

void install(const QString &logDir)
{
    const QString native = QDir::toNativeSeparators(logDir);
    wcsncpy_s(g_dir, reinterpret_cast<const wchar_t *>(native.utf16()), _TRUNCATE);
    SetUnhandledExceptionFilter(onUnhandled);
    std::set_terminate(onTerminate);
    std::signal(SIGABRT, onAbort);
    _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
    // dbghelp loads off the startup path, and before any crash can hold the loader lock.
    std::thread([logDir] {
        if (HMODULE lib = LoadLibraryExW(L"dbghelp.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32))
            g_writeDump = reinterpret_cast<MiniDumpWriteDumpFn>(GetProcAddress(lib, "MiniDumpWriteDump"));
        removeOldDumps(logDir);
    }).detach();
}

}  // namespace crash_handler
