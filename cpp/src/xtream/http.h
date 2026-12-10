#pragma once
// A blocking HTTP GET on WinHTTP, with the client's retry and timeout rules (the Python app's session had the same).
// Windows-only by design, like the rest of the app: no TLS plugin to ship, and
// it reads the system's proxy and certificate settings by itself.
//
// Call from worker threads only. One session may be used from many threads at once.

#include <QByteArray>
#include <QMutex>
#include <QSet>
#include <QString>

#include <functional>

namespace xtream {

struct HttpResult {
    enum Failure {
        None,
        InvalidUrl,
        TlsFailed,
        ConnectTimeout,
        ReadTimeout,
        NameNotResolved,
        Refused,
        ConnectionFailed,
    };

    Failure failure = None;
    int status = 0;
    QByteArray body;
    qint64 contentLength = -1;  // from the headers, -1 if unknown
    bool tooLarge = false;      // stopped at maxBytes
    bool stopped = false;       // onData said to stop
    QString finalUrl;           // where redirects ended
    QString contentType;        // the Content-Type header, empty if none

    bool ok() const { return failure == None; }
};

class HttpSession {
public:
    HttpSession();
    ~HttpSession();
    HttpSession(const HttpSession &) = delete;
    HttpSession &operator=(const HttpSession &) = delete;

    struct Options {
        double connectTimeout = 5.0;  // seconds, covers name lookup and the TCP/TLS connect
        double readTimeout = 15.0;    // seconds, between bytes of the answer
        qint64 maxBytes = -1;         // stop reading past this many bytes
        QString headers;              // extra request headers, each ending in CRLF; replaces any of the same name
        bool secureRedirectsOnly = false;  // never follow a redirect from https to http
        std::function<void(qint64 contentLength)> onHeaders;  // -1 if unknown
        // Takes the answer as it arrives instead of holding it in the result. Return false to stop.
        std::function<bool(const char *data, qsizetype size)> onData;
    };

    // Retries, as urllib3 was told to: connection errors once, 502/503/504 twice, never a read
    // timeout, and hands back the last answer. Only the second retry waits (0.8 s).
    HttpResult get(const QString &url, const Options &options);
    // One attempt: what a plain requests.get does.
    HttpResult getOnce(const QString &url, const Options &options);

    // Fails in-flight calls as a network error and refuses new ones.
    void close();

private:
    HttpResult attempt(const QString &url, const Options &options);

    void *m_session = nullptr;
    QMutex m_lock;
    QSet<void *> m_active;
    bool m_closed = false;
};

}  // namespace xtream
