#include "ui/textfmt.h"

#include <QChar>
#include <QHash>
#include <QList>
#include <QMutex>

#include <algorithm>
#include <iterator>

namespace textfmt {

namespace {

// Python's str.isspace, which is what \s means on a str.
bool isSpace(char32_t c)
{
    return (c >= 0x09 && c <= 0x0D) || (c >= 0x1C && c <= 0x20) || c == 0x85 || c == 0xA0 || c == 0x1680
        || (c >= 0x2000 && c <= 0x200A) || c == 0x2028 || c == 0x2029 || c == 0x202F || c == 0x205F || c == 0x3000;
}

bool isSymbol(char32_t c)
{
    if (c >= 0x1F000 && c <= 0x1FAFF)  // emoji and pictographs, skin-tone modifiers included
        return true;
    const QChar::Category category = QChar::category(c);
    return category == QChar::Symbol_Other || category == QChar::Symbol_Modifier;
}

bool isZeroWidth(char32_t c)
{
    return c == 0x200D || c == 0xFE0E || c == 0xFE0F;
}

bool isStripped(char32_t c)
{
    switch (c) {
    case U' ':
    case U'\t':
    case U'-':
    case 0x2013:
    case 0x2014:
    case U'|':
    case U':':
    case 0x2022:
    case 0xB7:
    case U'*':
    case U'.':
        return true;
    default:
        return false;
    }
}

QString fromCodePoints(const QList<uint> &points, qsizetype from, qsizetype to)
{
    return QString::fromUcs4(reinterpret_cast<const char32_t *>(points.constData()) + from, to - from);
}

// Bounded memo: the same names come back over and over (list builds, search, placeholder art).
template <class V>
class Memo {
public:
    explicit Memo(qsizetype limit) : m_limit(limit) {}

    template <class Make>
    V get(const QString &key, Make make)
    {
        {
            QMutexLocker guard(&m_lock);
            const auto it = m_values.constFind(key);
            if (it != m_values.constEnd())
                return *it;
        }
        V value = make();
        QMutexLocker guard(&m_lock);
        if (m_values.size() >= m_limit)
            m_values.clear();
        m_values.insert(key, value);
        return value;
    }

private:
    QMutex m_lock;
    QHash<QString, V> m_values;
    qsizetype m_limit;
};

QString cleanNameUncached(const QString &text)
{
    const QList<uint> points = text.toUcs4();
    QList<uint> kept;
    kept.reserve(points.size());
    bool lastWasSpace = false;
    for (char32_t c : points) {
        if (isZeroWidth(c) || isSymbol(c))
            continue;
        if (isSpace(c)) {
            if (!lastWasSpace)
                kept.append(U' ');
            lastWasSpace = true;
        } else {
            kept.append(c);
            lastWasSpace = false;
        }
    }
    qsizetype from = 0;
    qsizetype to = kept.size();
    while (from < to && isStripped(kept[from]))
        ++from;
    while (to > from && isStripped(kept[to - 1]))
        --to;
    if (from < to)
        return fromCodePoints(kept, from, to);
    // cleaned or text.strip()
    qsizetype a = 0;
    qsizetype b = points.size();
    while (a < b && isSpace(points[a]))
        ++a;
    while (b > a && isSpace(points[b - 1]))
        --b;
    return fromCodePoints(points, a, b);
}

}  // namespace

QString cleanName(const QString &text)
{
    if (text.isEmpty())
        return text;
    static Memo<QString> memo(65536);
    return memo.get(text, [&] { return cleanNameUncached(text); });
}

QString initials(const QString &name, int maxlen)
{
    const QList<uint> points = cleanName(name).toUcs4();
    QList<QList<uint>> words;
    QList<uint> word;
    for (char32_t c : points) {
        if (isSpace(c) || c == U'-' || c == U'_' || c == U'/' || c == U'|') {
            if (!word.isEmpty())
                words.append(word);
            word.clear();
        } else {
            word.append(c);
        }
    }
    if (!word.isEmpty())
        words.append(word);
    if (words.isEmpty())
        return QStringLiteral("?");
    if (words.size() == 1) {
        QList<uint> letters;
        for (char32_t c : words[0])
            if (QChar::isLetterOrNumber(c))
                letters.append(c);
        const QList<uint> &source = letters.isEmpty() ? words[0] : letters;
        return fromCodePoints(source, 0, qMin<qsizetype>(maxlen, source.size())).toUpper();
    }
    QList<uint> picked;
    for (qsizetype i = 0; i < words.size() && i < maxlen; ++i)
        if (QChar::isLetterOrNumber(words[i][0]))
            picked.append(words[i][0]);
    const QString out = fromCodePoints(picked, 0, picked.size()).toUpper();
    return out.isEmpty() ? QStringLiteral("?") : out;
}

int hueFor(const QString &name)
{
    const QString cleaned = cleanName(name);
    const QList<uint> points = (cleaned.isEmpty() ? name : cleaned).toUcs4();
    quint32 acc = 0;
    for (char32_t c : points)
        acc = acc * 31u + static_cast<quint32>(c);  // wraps at 32 bits, as the Python mask does
    // Skips the yellow-green band (~30-170), which turns muddy at the placeholder's lightness.
    return static_cast<int>((170u + acc % 220u) % 360u);
}

std::optional<QString> qualityOf(const QString &name)
{
    const QString upper = name.toUpper();
    if (upper.contains(QLatin1String("4K")) || upper.contains(QLatin1String("UHD")))
        return QStringLiteral("4k");
    if (upper.contains(QLatin1String("FHD")) || upper.contains(QLatin1String("HD")) || upper.contains(QLatin1String("HEVC")))
        return QStringLiteral("hd");
    return std::nullopt;
}

namespace {
#include "ui/casefold_table.inc"
}  // namespace

QString casefold(const QString &text)
{
    bool ascii = true;
    for (const QChar c : text) {
        if (c.unicode() >= 0x80) {
            ascii = false;
            break;
        }
    }
    if (ascii) {  // nearly every channel name, and a search box matches every name at each keystroke
        QString out = text;
        for (QChar &c : out)
            if (c.unicode() >= u'A' && c.unicode() <= u'Z')
                c = QChar(static_cast<char16_t>(c.unicode() + 32));
        return out;
    }
    QString out;
    out.reserve(text.size());
    const QList<uint> points = text.toUcs4();
    for (const uint code : points) {
        if (code >= u'A' && code <= u'Z') {
            out.append(QChar(static_cast<char16_t>(code + 32)));
            continue;
        }
        if (code < 0x80) {
            out.append(QChar(static_cast<char16_t>(code)));
            continue;
        }
        const auto *hit = std::lower_bound(std::begin(kFolds), std::end(kFolds), code, [](const auto &row, uint wanted) { return row.from < wanted; });
        if (hit != std::end(kFolds) && hit->from == code) {
            for (const char32_t to : hit->to)
                if (to)
                    out.append(QChar::fromUcs4(to));
        } else {
            out.append(QChar::fromUcs4(code));
        }
    }
    return out;
}

}  // namespace textfmt
