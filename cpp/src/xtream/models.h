#pragma once
// Categories, channels and EPG programmes.

#include <QMetaType>
#include <QString>

#include <optional>

struct Category {
    QString id;
    QString name;
};

// A single playable item. The playable URL is built on demand from the id and never cached,
// because the panel re-resolves stream URLs per request.
struct Stream {
    qint64 id = 0;  // stream_id
    QString name;
    QString category;  // category_name (resolved) or raw category_id
    QString icon;      // stream_icon URL, empty if none
    QString epgId;     // epg_channel_id, empty if none
    QString kind = QStringLiteral("live");
    std::optional<qint64> num;  // provider's channel number, for sorting
    QString categoryId;         // raw category id, empty if none
};

Q_DECLARE_METATYPE(Stream)

struct Programme {
    QString title;
    qint64 start = 0;  // unix ts
    qint64 end = 0;    // unix ts
    QString description;
};
