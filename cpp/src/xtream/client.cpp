#include "xtream/client.h"

#include "jsonutil.h"
#include "logging.h"

#include <QHash>
#include <QRegularExpression>
#include <QUrl>

#include <algorithm>

#include <winsock2.h>
#include <ws2tcpip.h>

namespace xtream {

namespace {

// Paths users paste along with the panel address (from the provider's email or an M3U link);
// everything from one of these onwards is dropped.
const char *const kPastedPaths[] = {"/player_api.php", "/panel_api.php", "/get.php", "/xmltv.php", "/c"};

// Connection-limit statuses: 429 is standard, 509 and 512 are what some Xtream/XUI builds send
// when max_connections is exhausted.
bool isOverLimit(int status)
{
    return status == 429 || status == 509 || status == 512;
}

bool isOkStatus(const QString &status)
{
    return status == QLatin1String("active") || status == QLatin1String("1") || status == QLatin1String("trial");
}

// An http://host:port with userinfo and IPv6 brackets handled, like urllib.parse.urlsplit.
struct Netloc {
    QString hostname;
    std::optional<int> port;
    bool badPort = false;
};

Netloc splitNetloc(const QString &netloc)
{
    Netloc out;
    QString rest = netloc.mid(netloc.lastIndexOf(QLatin1Char('@')) + 1);
    QString portText;
    if (rest.startsWith(QLatin1Char('['))) {
        const qsizetype close = rest.indexOf(QLatin1Char(']'));
        out.hostname = rest.mid(1, close > 0 ? close - 1 : -1);
        if (close > 0 && rest.size() > close + 1 && rest[close + 1] == QLatin1Char(':'))
            portText = rest.mid(close + 2);
    } else {
        const qsizetype colon = rest.indexOf(QLatin1Char(':'));
        out.hostname = colon >= 0 ? rest.left(colon) : rest;
        if (colon >= 0)
            portText = rest.mid(colon + 1);
    }
    if (!portText.isEmpty()) {
        bool ok = false;
        const int port = portText.toInt(&ok);
        const bool digits = std::all_of(portText.begin(), portText.end(), [](QChar c) { return c.isDigit(); });
        if (!ok || !digits || port < 0 || port > 65535)
            out.badPort = true;
        else
            out.port = port;
    }
    return out;
}

QString decodeEpgImpl(const QJsonValue &value)
{
    if (!jsonutil::truthy(value))
        return {};
    if (!value.isString())
        return jsonutil::str(value);
    const QString text = value.toString();
    QByteArray filtered;
    filtered.reserve(text.size());
    for (QChar c : text) {
        const ushort u = c.unicode();
        if ((u >= 'A' && u <= 'Z') || (u >= 'a' && u <= 'z') || (u >= '0' && u <= '9') || u == '+' || u == '/' || u == '=')
            filtered += static_cast<char>(u);
    }
    if (filtered.size() % 4 != 0)
        return text;  // base64 with bad padding: shown as it came
    return QString::fromUtf8(QByteArray::fromBase64(filtered)).trimmed();
}

QString inactiveMessage(const QString &status)
{
    return QStringLiteral("Your IPTV subscription is %1. Your username and "
                          "password are fine — contact your provider to renew or re-enable it.")
        .arg(status.toLower());
}

}  // namespace

std::pair<QString, QString> errorSummary(const std::exception_ptr &error)
{
    try {
        std::rethrow_exception(error);
    } catch (const TooManyConnectionsError &e) {
        return {QStringLiteral("Connection limit reached"), e.message()};
    } catch (const AccountInactiveError &e) {
        return {QStringLiteral("Subscription not active"), e.message()};
    } catch (const AuthError &e) {
        return {QStringLiteral("Sign-in rejected"), e.message()};
    } catch (const ProviderServerError &e) {
        return {QStringLiteral("The provider has a problem"), e.message()};
    } catch (const ProviderUnreachableError &e) {
        return {QStringLiteral("Can't reach the provider"), e.message()};
    } catch (const XtreamError &e) {
        return {QStringLiteral("Unexpected answer from the provider"), e.message()};
    } catch (const std::exception &e) {
        // Its text may embed a URL, so it's only ever redacted and logged.
        qCDebug(lcXtream) << "Unclassified client error:" << redact(QString::fromUtf8(e.what()));
    } catch (...) {
        qCDebug(lcXtream) << "Unclassified client error.";
    }
    return {QStringLiteral("Something went wrong"), QStringLiteral("An unexpected error occurred. Please try again.")};
}

namespace {

// urllib's urlsplit, as far as the scheme and the network location go.
qsizetype urlSchemeEnd(const QString &url)
{
    const qsizetype colon = url.indexOf(QLatin1Char(':'));
    if (colon <= 0)
        return -1;
    const auto isLetter = [](QChar c) { return (c >= QLatin1Char('a') && c <= QLatin1Char('z')) || (c >= QLatin1Char('A') && c <= QLatin1Char('Z')); };
    if (!isLetter(url.at(0)))
        return -1;
    for (qsizetype i = 1; i < colon; ++i) {
        const QChar c = url.at(i);
        if (!isLetter(c) && !(c >= QLatin1Char('0') && c <= QLatin1Char('9')) && c != QLatin1Char('+') && c != QLatin1Char('-') && c != QLatin1Char('.'))
            return -1;
    }
    return colon;
}

// What urlsplit refuses in a network location, whose ValueError the caller reads as a bad port: an unmatched bracket, anything
// before an opening one, anything but a port after a closing one, and a bracketed host that's not an IPv6 address.
bool badBrackets(const QString &netloc)
{
    if (netloc.contains(QLatin1Char('[')) != netloc.contains(QLatin1Char(']')))
        return true;
    const QString rest = netloc.mid(netloc.lastIndexOf(QLatin1Char('@')) + 1);
    const qsizetype open = rest.indexOf(QLatin1Char('['));
    if (open < 0)
        return false;
    if (open > 0)
        return true;
    const qsizetype close = rest.indexOf(QLatin1Char(']'));
    if (close < 0)
        return true;
    const QString after = rest.mid(close + 1);
    if (!after.isEmpty() && !after.startsWith(QLatin1Char(':')))
        return true;
    const QString host = rest.mid(1, close - 1);
    if (host.startsWith(QLatin1Char('v'))) {
        static const QRegularExpression future(QStringLiteral("\\Av[a-fA-F0-9]+\\..+\\z"), QRegularExpression::DotMatchesEverythingOption);
        return !future.match(host).hasMatch();
    }
    in6_addr address;
    return InetPtonW(AF_INET6, reinterpret_cast<const wchar_t *>(host.utf16()), &address) != 1;
}

QString urlScheme(const QString &url)
{
    const qsizetype end = urlSchemeEnd(url);
    return end < 0 ? QString() : url.left(end).toLower();
}

QString urlNetloc(const QString &url)
{
    const qsizetype start = urlSchemeEnd(url) + 1;  // 0 with no scheme
    if (url.mid(start, 2) != QLatin1String("//"))
        return {};
    qsizetype end = url.size();
    for (const QChar delimiter : {QLatin1Char('/'), QLatin1Char('?'), QLatin1Char('#')}) {
        const qsizetype found = url.indexOf(delimiter, start + 2);
        if (found >= 0)
            end = qMin(end, found);
    }
    return url.mid(start + 2, end - start - 2);
}

}  // namespace

QString decodeEpgText(const QJsonValue &value)
{
    return decodeEpgImpl(value);
}

std::shared_ptr<HttpSession> makeSession()
{
    return std::make_shared<HttpSession>();
}

XtreamClient::XtreamClient(const QString &host, QString username, QString password, double timeout,
                           std::shared_ptr<HttpSession> session, std::optional<double> connectTimeout)
    : m_host(normalizeHost(host)),
      m_username(std::move(username)),
      m_password(std::move(password)),
      m_timeout(timeout),
      m_connectTimeout(qMin(connectTimeout.value_or(kConnectTimeout), timeout)),
      m_session(session ? std::move(session) : makeSession())
{
}

void XtreamClient::close()
{
    m_session->close();
}

QString XtreamClient::normalizeHost(const QString &host)
{
    QString h = host.trimmed();
    if (h.isEmpty())
        return {};
    h = h.section(QLatin1Char('#'), 0, 0).section(QLatin1Char('?'), 0, 0).trimmed();
    if (!h.contains(QLatin1String("://"))) {
        qsizetype start = 0;
        while (start < h.size() && h[start] == QLatin1Char('/'))
            ++start;
        h = QStringLiteral("http://") + h.mid(start);
    }
    const auto stripSlashes = [](QString &s) {
        while (s.endsWith(QLatin1Char('/')))
            s.chop(1);
    };
    bool changed = true;
    while (changed) {
        changed = false;
        stripSlashes(h);
        const QString lower = h.toLower();
        for (const char *suffix : kPastedPaths) {
            const QLatin1String s{suffix, static_cast<qsizetype>(strlen(suffix))};
            if (lower.endsWith(s) && !lower.endsWith(QStringLiteral(":/") + s)) {
                h.chop(s.size());
                changed = true;
                break;
            }
        }
    }
    // h.partition("://"): rstrip above can have taken the separator's own slashes, from "http://".
    const qsizetype mark = h.indexOf(QLatin1String("://"));
    const QString scheme = (mark >= 0 ? h.left(mark) : h).toLower();
    const QString rest = mark >= 0 ? h.mid(mark + 3) : QString();
    const qsizetype slash = rest.indexOf(QLatin1Char('/'));
    const QString netloc = slash >= 0 ? rest.left(slash) : rest;
    const QString path = slash >= 0 ? rest.mid(slash) : QString();
    QString out = scheme + QLatin1String("://") + netloc.toLower() + path;
    stripSlashes(out);
    return out;
}

std::optional<QString> XtreamClient::hostProblem(const QString &host)
{
    const QString norm = normalizeHost(host);
    if (norm.isEmpty())
        return QStringLiteral("Enter the server address, e.g. http://panel.example.com:8080");
    // urlsplit drops these wherever they are, and leading controls and spaces.
    QString url = norm;
    url.remove(QLatin1Char('\t')).remove(QLatin1Char('\r')).remove(QLatin1Char('\n'));
    while (!url.isEmpty() && url.at(0).unicode() <= 0x20)
        url.remove(0, 1);
    const QString scheme = urlScheme(url);
    const QString netlocText = urlNetloc(url);
    const Netloc netloc = splitNetloc(netlocText);
    if (netloc.badPort || badBrackets(netlocText))
        return QStringLiteral("The port in the server address isn't a valid number.");
    if (scheme != QLatin1String("http") && scheme != QLatin1String("https"))
        return QStringLiteral("The server address must start with http:// or https://");
    if (netloc.hostname.isEmpty() || netlocText.contains(QLatin1Char(' ')))
        return QStringLiteral("That doesn't look like a server address — e.g. http://panel.example.com:8080");
    if (netloc.port == 0)
        return QStringLiteral("The port in the server address isn't a valid number.");
    return std::nullopt;
}

QString XtreamClient::displayHost() const
{
    QString out = m_host.section(QLatin1String("://"), -1);
    while (out.endsWith(QLatin1Char('/')))
        out.chop(1);
    while (out.startsWith(QLatin1Char('/')))
        out.remove(0, 1);
    return out.isEmpty() ? m_host : out;
}

void XtreamClient::throwNetwork(HttpResult::Failure failure) const
{
    const QString where = displayHost();
    switch (failure) {
    case HttpResult::InvalidUrl:
        throw ProviderUnreachableError(
            QStringLiteral("'%1' isn't a valid server address — it should look like http://panel.example.com:8080").arg(where));
    case HttpResult::TlsFailed:
        throw ProviderUnreachableError(
            QStringLiteral("Couldn't make a secure connection to %1. If your provider gave you an http:// address, use that instead.")
                .arg(where));
    case HttpResult::ConnectTimeout:
        throw ProviderUnreachableError(
            QStringLiteral("Timed out connecting to %1 — the server may be down, or the address/port may be wrong.").arg(where));
    case HttpResult::ReadTimeout:
        throw ProviderUnreachableError(
            QStringLiteral("%1 connected but didn't answer in time — the provider may be overloaded. Try again in a moment.").arg(where));
    case HttpResult::NameNotResolved:
        throw ProviderUnreachableError(
            QStringLiteral("Couldn't find the server '%1' — check the address and your internet connection.").arg(where));
    case HttpResult::Refused:
        throw ProviderUnreachableError(
            QStringLiteral("%1 refused the connection — check the port, or the server may be down.").arg(where));
    case HttpResult::None:
    case HttpResult::ConnectionFailed:
        break;
    }
    throw ProviderUnreachableError(
        QStringLiteral("Couldn't connect to %1 — check your internet connection, or the server may be down.").arg(where));
}

void XtreamClient::throwStatus(int status) const
{
    const QString where = displayHost();
    if (status == 401)
        throw AuthError(QStringLiteral("The provider rejected the username or password."));
    if (isOverLimit(status))
        throw TooManyConnectionsError(
            QStringLiteral("Your account's connection limit is in use — stop playback on your other devices, then try again."), status);
    if (status == 403)
        throw ProviderServerError(
            QStringLiteral("%1 refused access (HTTP 403) — the account may be blocked, or the provider is blocking this connection.").arg(where),
            status);
    if (status == 404)
        throw ProviderServerError(
            QStringLiteral("%1 has no IPTV panel at that address (HTTP 404) — check the host and port.").arg(where), status);
    if (status >= 500)
        throw ProviderServerError(
            QStringLiteral("The provider's server is having trouble (HTTP %1). Try again in a minute.").arg(status), status);
    throw ProviderServerError(QStringLiteral("The provider returned HTTP %1.").arg(status), status);
}

QJsonValue XtreamClient::api(const QList<std::pair<QString, QString>> &params, std::optional<Timeout> timeout)
{
    const auto encode = [](const QString &s) { return QString::fromLatin1(QUrl::toPercentEncoding(s)); };
    QString url = m_host + QStringLiteral("/player_api.php?username=") + encode(m_username) + QStringLiteral("&password=") + encode(m_password);
    QString action = QStringLiteral("auth");
    for (const auto &[key, value] : params) {
        url += QLatin1Char('&') + key + QLatin1Char('=') + encode(value);
        if (key == QLatin1String("action"))
            action = value;
    }
    HttpSession::Options options;
    options.connectTimeout = timeout ? timeout->connect : m_connectTimeout;
    options.readTimeout = timeout ? timeout->read : m_timeout;
    const HttpResult result = m_session->get(url, options);
    if (!result.ok()) {
        qCDebug(lcXtream) << "API" << action << "failed:" << static_cast<int>(result.failure);
        throwNetwork(result.failure);
    }
    if (result.status >= 400) {
        qCDebug(lcXtream) << "API" << action << "returned HTTP" << result.status;
        throwStatus(result.status);
    }
    QJsonValue value;
    bool ok = jsonutil::parse(result.body, &value);
    // requests decodes a body that isn't valid UTF-8 tolerantly, and some panels send Latin-1.
    if (!ok && !jsonutil::isValidUtf8(result.body))
        ok = jsonutil::parse(QString::fromUtf8(result.body).toUtf8(), &value);
    if (!ok)
        throw XtreamError(QStringLiteral("%1 didn't answer like an IPTV panel (HTTP %2, not JSON) — check the host address.")
                              .arg(displayHost(), QString::number(result.status)));
    return value;
}

QJsonObject XtreamClient::authenticate(std::optional<Timeout> timeout)
{
    const QJsonValue data = api({}, timeout);
    if (!data.isObject())  // several panels answer a bad login with [] or null
        throw AuthError(QStringLiteral("The provider didn't accept this login — check the username and password."));
    const QJsonValue infoValue = data.toObject().value(QLatin1String("user_info"));
    const QJsonObject info = infoValue.isObject() ? infoValue.toObject() : QJsonObject();
    const QString rawStatus = jsonutil::strOr(info.value(QLatin1String("status")), {}).trimmed();
    const QString status = rawStatus.toLower();
    const QJsonValue auth = info.value(QLatin1String("auth"));
    const bool hasAuth = !auth.isUndefined() && !auth.isNull();
    // Some panels send auth=0 together with status=Expired/Disabled; the status is the more
    // specific answer, so check it first.
    if (!status.isEmpty() && !isOkStatus(status) && hasAuth)
        throw AccountInactiveError(inactiveMessage(rawStatus));
    if (jsonutil::str(auth) != QLatin1String("1")) {
        const QString message = jsonutil::strOr(info.value(QLatin1String("message")), {}).trimmed();
        throw AuthError(message.isEmpty() ? QStringLiteral("The provider rejected the username or password.") : message);
    }
    qCInfo(lcXtream).noquote() << QStringLiteral("Auth OK (status=%1, max_connections=%2, exp_date=%3).")
                                      .arg(jsonutil::str(info.value(QLatin1String("status"))),
                                           jsonutil::str(info.value(QLatin1String("max_connections"))),
                                           jsonutil::str(info.value(QLatin1String("exp_date"))));
    return info;
}

QList<Category> XtreamClient::getCategories()
{
    const QJsonValue data = api({{QStringLiteral("action"), QStringLiteral("get_live_categories")}});
    QList<Category> categories;
    if (data.isArray()) {
        const QJsonArray array = data.toArray();
        categories.reserve(array.size());
        for (const QJsonValue &item : array) {
            if (!item.isObject())
                continue;
            const QJsonObject o = item.toObject();
            const QJsonValue rawId = o.value(QLatin1String("category_id"));
            if (rawId.isUndefined() || rawId.isNull())
                continue;
            const QString id = jsonutil::str(rawId).trimmed();
            if (id.isEmpty())
                continue;
            categories.append({id, jsonutil::strOr(o.value(QLatin1String("category_name")), id)});
        }
    }
    {
        QMutexLocker guard(&m_lock);
        m_categoryNames.clear();
        for (const Category &c : std::as_const(categories))
            m_categoryNames.insert(c.id, c.name);
    }
    qCInfo(lcXtream).noquote() << QStringLiteral("Fetched %1 live categories.").arg(categories.size());
    return categories;
}

QList<Stream> XtreamClient::getStreams(const QString &categoryId)
{
    QList<std::pair<QString, QString>> params{{QStringLiteral("action"), QStringLiteral("get_live_streams")}};
    if (!categoryId.isEmpty() && categoryId != QLatin1String("all"))
        params.append({QStringLiteral("category_id"), categoryId});
    const QJsonValue data = api(params);
    QList<Stream> streams;
    if (data.isArray()) {
        const QJsonArray array = data.toArray();
        streams.reserve(array.size());
        QHash<QString, QString> names;
        {
            QMutexLocker guard(&m_lock);
            names = m_categoryNames;
        }
        for (const QJsonValue &item : array) {
            if (!item.isObject())
                continue;
            const QJsonObject o = item.toObject();
            const std::optional<qint64> id = jsonutil::toInt(o.value(QLatin1String("stream_id")));
            if (!id)
                continue;
            const QString rawCategory = jsonutil::strOr(o.value(QLatin1String("category_id")), {});
            Stream s;
            s.id = *id;
            s.name = jsonutil::strOr(o.value(QLatin1String("name")), QStringLiteral("Channel %1").arg(*id)).trimmed();
            s.category = names.value(rawCategory, rawCategory);
            s.icon = jsonutil::strOr(o.value(QLatin1String("stream_icon")), {});
            s.epgId = jsonutil::strOr(o.value(QLatin1String("epg_channel_id")), {});
            s.num = jsonutil::toInt(o.value(QLatin1String("num")));
            s.categoryId = rawCategory;
            streams.append(std::move(s));
        }
    }
    qCInfo(lcXtream).noquote() << QStringLiteral("Fetched %1 live streams%2.")
                                      .arg(QString::number(streams.size()),
                                           categoryId.isEmpty() ? QString() : QStringLiteral(" for category %1").arg(categoryId));
    return streams;
}

QJsonArray XtreamClient::getShortEpg(qint64 streamId, int limit)
{
    const QJsonValue data = api({{QStringLiteral("action"), QStringLiteral("get_short_epg")},
                                 {QStringLiteral("stream_id"), QString::number(streamId)},
                                 {QStringLiteral("limit"), QString::number(limit)}});
    if (data.isObject()) {
        const QJsonValue listings = data.toObject().value(QLatin1String("epg_listings"));
        if (listings.isArray())
            return listings.toArray();
    }
    return {};
}

QList<Programme> XtreamClient::getSimpleDataTable(qint64 streamId)
{
    const QJsonValue data = api({{QStringLiteral("action"), QStringLiteral("get_simple_data_table")},
                                 {QStringLiteral("stream_id"), QString::number(streamId)}});
    QList<Programme> out;
    const QJsonValue listings = data.isObject() ? data.toObject().value(QLatin1String("epg_listings")) : QJsonValue();
    if (listings.isArray()) {
        const QJsonArray array = listings.toArray();
        for (const QJsonValue &item : array) {
            if (!item.isObject())
                continue;
            const QJsonObject o = item.toObject();
            const std::optional<qint64> start = jsonutil::toInt(o.value(QLatin1String("start_timestamp")));
            const std::optional<qint64> end = jsonutil::toInt(o.value(QLatin1String("stop_timestamp")));
            if (!start || !end)
                continue;
            QString title = decodeEpgImpl(o.value(QLatin1String("title")));
            if (title.isEmpty())
                title = QStringLiteral("—");
            out.append({title, *start, *end, decodeEpgImpl(o.value(QLatin1String("description")))});
        }
    }
    std::stable_sort(out.begin(), out.end(), [](const Programme &a, const Programme &b) { return a.start < b.start; });
    return out;
}

QString XtreamClient::buildUrl(const Stream &stream, QString format) const
{
    while (format.startsWith(QLatin1Char('.')))
        format.remove(0, 1);
    format = format.toLower();
    if (format != QLatin1String("ts") && format != QLatin1String("m3u8"))
        format = QStringLiteral("ts");
    // Not QString::arg: percent-encoded credentials hold things like %2B, which a chained arg() would
    // read as its own placeholders.
    return m_host + QLatin1String("/live/") + QString::fromLatin1(QUrl::toPercentEncoding(m_username)) + QLatin1Char('/')
        + QString::fromLatin1(QUrl::toPercentEncoding(m_password)) + QLatin1Char('/') + QString::number(stream.id) + QLatin1Char('.')
        + format;
}

}  // namespace xtream
