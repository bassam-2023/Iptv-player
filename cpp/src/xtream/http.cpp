#include "xtream/http.h"

#include <QList>
#include <QStringList>
#include <QThread>
#include <QUrl>
#include <QtGlobal>

#include <winsock2.h>
#include <ws2tcpip.h>

#include <windows.h>

#include <winhttp.h>

namespace xtream {

namespace {

// A real-ish UA avoids some panels rejecting a library's default.
const wchar_t kUserAgent[] = L"Mozilla/5.0 (Windows NT 10.0; Win64; x64) IPTVPlayer/1.0";

const wchar_t *wide(const QString &s)
{
    return reinterpret_cast<const wchar_t *>(s.utf16());
}

int toMs(double seconds)
{
    return qMax(1, static_cast<int>(seconds * 1000.0));
}

HttpResult::Failure mapError(DWORD error, bool waitingForAnswer)
{
    switch (error) {
    case ERROR_WINHTTP_INVALID_URL:
    case ERROR_WINHTTP_UNRECOGNIZED_SCHEME:
        return HttpResult::InvalidUrl;
    case ERROR_WINHTTP_NAME_NOT_RESOLVED:
        return HttpResult::NameNotResolved;
    case ERROR_WINHTTP_TIMEOUT:
        return waitingForAnswer ? HttpResult::ReadTimeout : HttpResult::ConnectTimeout;
    case ERROR_WINHTTP_SECURE_FAILURE:
    case ERROR_WINHTTP_SECURE_CERT_CN_INVALID:
    case ERROR_WINHTTP_SECURE_CERT_DATE_INVALID:
    case ERROR_WINHTTP_SECURE_CERT_REV_FAILED:
    case ERROR_WINHTTP_SECURE_CERT_REVOKED:
    case ERROR_WINHTTP_SECURE_CERT_WRONG_USAGE:
    case ERROR_WINHTTP_SECURE_CHANNEL_ERROR:
    case ERROR_WINHTTP_SECURE_INVALID_CA:
    case ERROR_WINHTTP_SECURE_INVALID_CERT:
        return HttpResult::TlsFailed;
    default:
        return HttpResult::ConnectionFailed;
    }
}

// WinHTTP says "cannot connect" for a refused port and an unreachable host alike, and the error
// message tells the user to check the port only for the first. This asks the socket, once, on
// the failure path. It answers fast: a refused port refuses at once.
bool connectionRefused(const QUrl &url)
{
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0)
        return false;
    bool refused = false;
    addrinfoW hints{};
    hints.ai_socktype = SOCK_STREAM;
    addrinfoW *found = nullptr;
    const QString host = url.host();
    const QString port = QString::number(url.port(url.scheme() == QLatin1String("https") ? 443 : 80));
    if (GetAddrInfoW(wide(host), wide(port), &hints, &found) == 0 && found) {
        const SOCKET s = socket(found->ai_family, found->ai_socktype, found->ai_protocol);
        if (s != INVALID_SOCKET) {
            u_long nonBlocking = 1;
            ioctlsocket(s, FIONBIO, &nonBlocking);
            if (connect(s, found->ai_addr, static_cast<int>(found->ai_addrlen)) == SOCKET_ERROR
                && WSAGetLastError() == WSAEWOULDBLOCK) {
                fd_set failed;
                FD_ZERO(&failed);
                FD_SET(s, &failed);
                fd_set writable = failed;
                // A refused port on this OS still takes about 2 s: it retries the SYN.
                TIMEVAL wait{3, 0};
                if (select(0, nullptr, &writable, &failed, &wait) > 0 && FD_ISSET(s, &failed)) {
                    int error = 0;
                    int size = sizeof(error);
                    getsockopt(s, SOL_SOCKET, SO_ERROR, reinterpret_cast<char *>(&error), &size);
                    refused = error == WSAECONNREFUSED;
                }
            }
            closesocket(s);
        }
        FreeAddrInfoW(found);
    }
    WSACleanup();
    return refused;
}

QString environmentValue(const char *lower, const char *upper)
{
    const QString low = qEnvironmentVariable(lower);
    return low.isEmpty() ? qEnvironmentVariable(upper) : low;
}

// requests' rule: environment proxies win over the system's, and NO_PROXY bypasses them. With
// none set, the session's automatic setting reads the system's own.
QString environmentProxyFor(const QUrl &url)
{
    const QString proxy = url.scheme() == QLatin1String("https") ? environmentValue("https_proxy", "HTTPS_PROXY")
                                                                 : environmentValue("http_proxy", "HTTP_PROXY");
    if (proxy.isEmpty())
        return {};
    const QString noProxy = environmentValue("no_proxy", "NO_PROXY");
    const QString host = url.host().toLower();
    const QStringList entries = noProxy.split(QLatin1Char(','), Qt::SkipEmptyParts);
    for (const QString &raw : entries) {
        QString entry = raw.trimmed().toLower();
        if (entry == QLatin1String("*"))
            return {};
        if (entry.startsWith(QLatin1Char('.')))
            entry.remove(0, 1);
        if (host == entry || host.endsWith(QLatin1Char('.') + entry))
            return {};
    }
    QUrl parsed(proxy.contains(QLatin1String("://")) ? proxy : QStringLiteral("http://") + proxy);
    return parsed.host() + QLatin1Char(':') + QString::number(parsed.port(80));
}

}  // namespace

HttpSession::HttpSession()
{
    // A request can only override the proxy on a session that doesn't look one up by itself.
    const bool environmentProxies = !environmentValue("http_proxy", "HTTP_PROXY").isEmpty()
        || !environmentValue("https_proxy", "HTTPS_PROXY").isEmpty();
    HINTERNET session = WinHttpOpen(kUserAgent, environmentProxies ? WINHTTP_ACCESS_TYPE_NO_PROXY : WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                                    WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    m_session = session;
    if (!session)
        return;
    DWORD redirect = WINHTTP_OPTION_REDIRECT_POLICY_ALWAYS;  // requests follows http <-> https too
    WinHttpSetOption(session, WINHTTP_OPTION_REDIRECT_POLICY, &redirect, sizeof(redirect));
    DWORD decompress = WINHTTP_DECOMPRESSION_FLAG_ALL;
    WinHttpSetOption(session, WINHTTP_OPTION_DECOMPRESSION, &decompress, sizeof(decompress));
    // The EPG rows, category loads and logo fetches fan out on the worker pools.
    DWORD connections = 32;
    WinHttpSetOption(session, WINHTTP_OPTION_MAX_CONNS_PER_SERVER, &connections, sizeof(connections));
    DWORD protocols = WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2 | WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_3;
    if (!WinHttpSetOption(session, WINHTTP_OPTION_SECURE_PROTOCOLS, &protocols, sizeof(protocols))) {
        protocols = WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2;  // this Windows has no TLS 1.3 here
        WinHttpSetOption(session, WINHTTP_OPTION_SECURE_PROTOCOLS, &protocols, sizeof(protocols));
    }
}

HttpSession::~HttpSession()
{
    close();
}

void HttpSession::close()
{
    QMutexLocker guard(&m_lock);
    if (m_closed)
        return;
    m_closed = true;
    for (void *request : std::as_const(m_active))
        WinHttpCloseHandle(request);  // the blocked call returns with an error
    m_active.clear();
    if (m_session)
        WinHttpCloseHandle(m_session);
    m_session = nullptr;
}

HttpResult HttpSession::get(const QString &url, const Options &options)
{
    int connectRetries = 1;
    int statusRetries = 2;
    int retried = 0;
    while (true) {
        HttpResult result = attempt(url, options);
        const bool connectError = result.failure == HttpResult::NameNotResolved || result.failure == HttpResult::Refused
            || result.failure == HttpResult::ConnectTimeout || result.failure == HttpResult::ConnectionFailed;
        bool again = false;
        if (connectError && connectRetries > 0) {
            --connectRetries;
            again = true;
        } else if (result.ok() && (result.status == 502 || result.status == 503 || result.status == 504)
                   && statusRetries > 0) {
            --statusRetries;
            again = true;
        }
        if (!again)
            return result;
        // backoff_factor 0.4, none before the first retry.
        if (++retried >= 2)
            QThread::msleep(800);
    }
}

HttpResult HttpSession::getOnce(const QString &url, const Options &options)
{
    return attempt(url, options);
}

HttpResult HttpSession::attempt(const QString &url, const Options &options)
{
    HttpResult result;
    const QUrl parsed(url, QUrl::StrictMode);
    const QString scheme = parsed.scheme().toLower();
    if (!parsed.isValid() || parsed.host().isEmpty() || (scheme != QLatin1String("http") && scheme != QLatin1String("https"))) {
        result.failure = HttpResult::InvalidUrl;
        return result;
    }
    const bool secure = scheme == QLatin1String("https");
    const int port = parsed.port(secure ? 443 : 80);
    if (port <= 0 || port > 65535) {
        result.failure = HttpResult::InvalidUrl;
        return result;
    }
    const QString host = parsed.host(QUrl::EncodeUnicode);
    const QString target = QString::fromLatin1(parsed.toEncoded(QUrl::RemoveScheme | QUrl::RemoveAuthority | QUrl::RemoveFragment));

    HINTERNET connection = nullptr;
    HINTERNET request = nullptr;
    {
        QMutexLocker guard(&m_lock);
        if (m_closed || !m_session) {
            result.failure = HttpResult::ConnectionFailed;
            return result;
        }
        connection = WinHttpConnect(static_cast<HINTERNET>(m_session), wide(host), static_cast<INTERNET_PORT>(port), 0);
        if (connection) {
            request = WinHttpOpenRequest(connection, L"GET", wide(target.isEmpty() ? QStringLiteral("/") : target), nullptr,
                                         WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES,
                                         secure ? WINHTTP_FLAG_SECURE : 0);
            if (request)
                m_active.insert(request);
        }
        if (!request) {
            result.failure = mapError(GetLastError(), false);
            if (connection)
                WinHttpCloseHandle(connection);
            return result;
        }
    }

    const auto finish = [&] {
        QMutexLocker guard(&m_lock);
        if (m_active.remove(request))  // close() may have closed it already
            WinHttpCloseHandle(request);
        WinHttpCloseHandle(connection);
    };

    const int connectMs = toMs(options.connectTimeout);
    const int readMs = toMs(options.readTimeout);
    WinHttpSetTimeouts(request, connectMs, connectMs, readMs, readMs);
    // WinHttpSetTimeouts doesn't cover the wait for the answer's headers, which defaults to 90 s.
    DWORD headerMs = static_cast<DWORD>(readMs);
    WinHttpSetOption(request, WINHTTP_OPTION_RECEIVE_RESPONSE_TIMEOUT, &headerMs, sizeof(headerMs));

    const QString proxy = environmentProxyFor(parsed);
    if (!proxy.isEmpty()) {
        WINHTTP_PROXY_INFO info{};
        info.dwAccessType = WINHTTP_ACCESS_TYPE_NAMED_PROXY;
        info.lpszProxy = const_cast<wchar_t *>(wide(proxy));
        WinHttpSetOption(request, WINHTTP_OPTION_PROXY, &info, sizeof(info));
    }

    if (options.secureRedirectsOnly) {
        DWORD redirect = WINHTTP_OPTION_REDIRECT_POLICY_DISALLOW_HTTPS_TO_HTTP;
        WinHttpSetOption(request, WINHTTP_OPTION_REDIRECT_POLICY, &redirect, sizeof(redirect));
    }
    if (!options.headers.isEmpty())
        WinHttpAddRequestHeaders(request, wide(options.headers), static_cast<DWORD>(-1), WINHTTP_ADDREQ_FLAG_ADD | WINHTTP_ADDREQ_FLAG_REPLACE);

    if (!WinHttpSendRequest(request, WINHTTP_NO_ADDITIONAL_HEADERS, 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0)) {
        const DWORD error = GetLastError();
        result.failure = mapError(error, false);
        if (error == ERROR_WINHTTP_CANNOT_CONNECT && proxy.isEmpty() && connectionRefused(parsed))
            result.failure = HttpResult::Refused;
        finish();
        return result;
    }
    if (!WinHttpReceiveResponse(request, nullptr)) {
        const DWORD error = GetLastError();
        result.failure = mapError(error, true);
        if (error == ERROR_WINHTTP_CANNOT_CONNECT && proxy.isEmpty() && connectionRefused(parsed))
            result.failure = HttpResult::Refused;
        finish();
        return result;
    }

    DWORD status = 0;
    DWORD size = sizeof(status);
    WinHttpQueryHeaders(request, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX, &status,
                        &size, WINHTTP_NO_HEADER_INDEX);
    result.status = static_cast<int>(status);

    DWORD typeBytes = 0;
    WinHttpQueryHeaders(request, WINHTTP_QUERY_CONTENT_TYPE, WINHTTP_HEADER_NAME_BY_INDEX, nullptr, &typeBytes, WINHTTP_NO_HEADER_INDEX);
    if (typeBytes > 0) {
        QList<wchar_t> type(typeBytes / sizeof(wchar_t) + 1, L'\0');
        if (WinHttpQueryHeaders(request, WINHTTP_QUERY_CONTENT_TYPE, WINHTTP_HEADER_NAME_BY_INDEX, type.data(), &typeBytes, WINHTTP_NO_HEADER_INDEX))
            result.contentType = QString::fromWCharArray(type.constData());
    }

    DWORD urlBytes = 0;
    WinHttpQueryOption(request, WINHTTP_OPTION_URL, nullptr, &urlBytes);
    if (urlBytes > 0) {
        QList<wchar_t> finalUrl(urlBytes / sizeof(wchar_t) + 1, L'\0');
        if (WinHttpQueryOption(request, WINHTTP_OPTION_URL, finalUrl.data(), &urlBytes))
            result.finalUrl = QString::fromWCharArray(finalUrl.constData());
    }

    DWORD length = 0;
    size = sizeof(length);
    if (WinHttpQueryHeaders(request, WINHTTP_QUERY_CONTENT_LENGTH | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX,
                            &length, &size, WINHTTP_NO_HEADER_INDEX)) {
        result.contentLength = static_cast<qint64>(length);
        if (options.maxBytes >= 0 && result.contentLength > options.maxBytes) {
            result.tooLarge = true;
            finish();
            return result;
        }
        if (result.contentLength > 0 && !options.onData)
            result.body.reserve(result.contentLength);
    }
    if (options.onHeaders)
        options.onHeaders(result.contentLength);

    char buffer[64 * 1024];
    while (true) {
        DWORD read = 0;
        if (!WinHttpReadData(request, buffer, sizeof(buffer), &read)) {
            result.failure = mapError(GetLastError(), true);
            result.body.clear();
            break;
        }
        if (read == 0)
            break;
        if (options.onData) {
            if (!options.onData(buffer, static_cast<qsizetype>(read))) {
                result.stopped = true;
                break;
            }
            continue;
        }
        result.body.append(buffer, static_cast<qsizetype>(read));
        if (options.maxBytes >= 0 && result.body.size() > options.maxBytes) {
            result.tooLarge = true;
            break;
        }
    }
    finish();
    return result;
}

}  // namespace xtream
