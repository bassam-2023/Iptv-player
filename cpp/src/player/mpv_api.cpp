#include "player/mpv_api.h"

#include <windows.h>

MpvApi mpvapi;

bool loadMpvApi(const QString &dllPath, QString *error)
{
    // LOAD_WITH_ALTERED_SEARCH_PATH: the DLL's own folder wins for its dependencies.
    HMODULE lib = LoadLibraryExW(reinterpret_cast<LPCWSTR>(dllPath.utf16()), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!lib) {
        *error = QStringLiteral("LoadLibrary failed for %1 (error %2)").arg(dllPath, QString::number(GetLastError()));
        return false;
    }
    bool ok = true;
    const auto resolve = [&](auto &slot, const char *name) {
        slot = reinterpret_cast<std::remove_reference_t<decltype(slot)>>(GetProcAddress(lib, name));
        if (!slot) {
            *error = QStringLiteral("libmpv has no %1").arg(QLatin1String(name));
            ok = false;
        }
    };
    resolve(mpvapi.create, "mpv_create");
    resolve(mpvapi.initialize, "mpv_initialize");
    resolve(mpvapi.terminate_destroy, "mpv_terminate_destroy");
    resolve(mpvapi.set_option_string, "mpv_set_option_string");
    resolve(mpvapi.set_property_string, "mpv_set_property_string");
    resolve(mpvapi.set_property_async, "mpv_set_property_async");
    resolve(mpvapi.get_property_string, "mpv_get_property_string");
    resolve(mpvapi.observe_property, "mpv_observe_property");
    resolve(mpvapi.request_log_messages, "mpv_request_log_messages");
    resolve(mpvapi.command_async, "mpv_command_async");
    resolve(mpvapi.wait_event, "mpv_wait_event");
    resolve(mpvapi.wakeup, "mpv_wakeup");
    resolve(mpvapi.free, "mpv_free");
    resolve(mpvapi.error_string, "mpv_error_string");
    resolve(mpvapi.render_context_create, "mpv_render_context_create");
    resolve(mpvapi.render_context_free, "mpv_render_context_free");
    resolve(mpvapi.render_context_render, "mpv_render_context_render");
    resolve(mpvapi.render_context_set_update_callback, "mpv_render_context_set_update_callback");
    return ok;
}
