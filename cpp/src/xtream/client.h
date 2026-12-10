#pragma once
// The Xtream Codes player_api.php client.
//
// Credentials are never logged and never appear in an error message: failures are classified
// into short user-facing errors. All calls block, so make them off the GUI thread (ui/workers.h).

#include "xtream/http.h"
#include "xtream/models.h"
#include "xtream/redact.h"

#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QJsonValue>
#include <QList>
#include <QMutex>
#include <QString>

#include <exception>
#include <memory>
#include <optional>
#include <utility>

namespace xtream {

// Base error for any Xtream API failure. message() is always safe to show the user.
class XtreamError : public std::exception {
public:
    explicit XtreamError(QString message) : m_message(std::move(message)), m_utf8(m_message.toUtf8()) {}
    const QString &message() const { return m_message; }
    const char *what() const noexcept override { return m_utf8.constData(); }

private:
    QString m_message;
    QByteArray m_utf8;
};

// Wrong credentials or a rejected login.
class AuthError : public XtreamError {
    using XtreamError::XtreamError;
};

// The account authenticated but is expired, disabled or banned. The credentials are fine, so UI
// should not answer this with a re-enter-your-password form.
class AccountInactiveError : public AuthError {
    using AuthError::AuthError;
};

// No usable answer from the panel: DNS, refused, timeout, TLS, bad URL.
class ProviderUnreachableError : public XtreamError {
    using XtreamError::XtreamError;
};

// The panel answered with an HTTP error status (5xx, 403, 404 ...).
class ProviderServerError : public XtreamError {
public:
    ProviderServerError(QString message, int status) : XtreamError(std::move(message)), m_status(status) {}
    int status() const { return m_status; }

private:
    int m_status;
};

// The account's connection limit is in use (HTTP 429, 509 or 512, depending on the panel software).
class TooManyConnectionsError : public ProviderServerError {
    using ProviderServerError::ProviderServerError;
};

// (headline, detail) for showing any client failure to the user. The headline names the kind of
// problem, so "your other device is watching" never reads as "the server is down".
std::pair<QString, QString> errorSummary(const std::exception_ptr &error);

std::shared_ptr<HttpSession> makeSession();

// EPG text as it comes off the wire: base64 when it can be, shown as it came when it can't, trimmed.
QString decodeEpgText(const QJsonValue &value);

class XtreamClient {
public:
    static constexpr double kConnectTimeout = 5.0;

    XtreamClient(const QString &host, QString username, QString password, double timeout = 15.0,
                 std::shared_ptr<HttpSession> session = nullptr, std::optional<double> connectTimeout = std::nullopt);

    void close();  // in-flight calls on worker threads simply fail as a network error

    static QString normalizeHost(const QString &host);
    // Why host can't be a panel address (a short hint), or nothing if it looks usable.
    static std::optional<QString> hostProblem(const QString &host);

    const QString &host() const { return m_host; }
    const QString &username() const { return m_username; }
    QString displayHost() const;

    struct Timeout {
        double connect;
        double read;
    };

    // Validates the login and returns user_info. Throws AuthError, AccountInactiveError or
    // another XtreamError if the panel can't be reached.
    QJsonObject authenticate(std::optional<Timeout> timeout = std::nullopt);
    QList<Category> getCategories();
    // categoryId empty or "all": every live stream, which can be large.
    QList<Stream> getStreams(const QString &categoryId = {});
    QJsonArray getShortEpg(qint64 streamId, int limit = 4);
    QList<Programme> getSimpleDataTable(qint64 streamId);
    QString buildUrl(const Stream &stream, QString format = QStringLiteral("ts")) const;

private:
    QJsonValue api(const QList<std::pair<QString, QString>> &params, std::optional<Timeout> timeout = std::nullopt);
    [[noreturn]] void throwNetwork(HttpResult::Failure failure) const;
    [[noreturn]] void throwStatus(int status) const;

    QString m_host;
    QString m_username;
    QString m_password;
    double m_timeout;
    double m_connectTimeout;
    std::shared_ptr<HttpSession> m_session;
    QMutex m_lock;  // worker threads share the id -> name cache
    QHash<QString, QString> m_categoryNames;
};

}  // namespace xtream
