// Measurements for the port's decisions. Never shipped. Prints JSON.
//
//   iptv_bench json [channels]   parse a channel list the size of a big panel's, as the client does

#include "updater.h"

#include <cstdio>
#include <optional>

#include "jsonutil.h"
#include "xtream/models.h"

#include <QElapsedTimer>
#include <QJsonArray>
#include <QJsonObject>

#include <algorithm>
#include <cstdio>
#include <vector>

namespace {

QByteArray channelList(int channels)
{
    QByteArray out = "[";
    out.reserve(channels * 280);
    for (int i = 0; i < channels; ++i) {
        if (i)
            out += ',';
        out += "{\"num\":" + QByteArray::number(i + 1) + ",\"name\":\"AR | Channel number " + QByteArray::number(i)
            + " FHD\",\"stream_type\":\"live\",\"stream_id\":" + QByteArray::number(160000 + i)
            + ",\"stream_icon\":\"http:\\/\\/logos.example.com\\/images\\/" + QByteArray::number(i)
            + ".png\",\"epg_channel_id\":\"channel" + QByteArray::number(i)
            + ".example\",\"added\":\"1600000000\",\"is_adult\":0,\"category_id\":\"" + QByteArray::number(700 + i % 72)
            + "\",\"category_ids\":[" + QByteArray::number(700 + i % 72) + "],\"custom_sid\":null,\"tv_archive\":0,\"direct_source\":\"\",\"tv_archive_duration\":0}";
    }
    out += ']';
    return out;
}

double median(std::vector<double> values)
{
    std::sort(values.begin(), values.end());
    return values[values.size() / 2];
}

int benchJson(int channels)
{
    const QByteArray text = channelList(channels);
    std::vector<double> parse;
    std::vector<double> build;
    for (int run = 0; run < 9; ++run) {
        QElapsedTimer clock;
        clock.start();
        QJsonValue value;
        if (!jsonutil::parse(text, &value))
            return 1;
        parse.push_back(static_cast<double>(clock.nsecsElapsed()) / 1e6);
        clock.restart();
        QList<Stream> streams;
        const QJsonArray array = value.toArray();
        streams.reserve(array.size());
        for (const QJsonValue &item : array) {
            const QJsonObject o = item.toObject();
            Stream s;
            s.id = *jsonutil::toInt(o.value(QLatin1String("stream_id")));
            s.name = jsonutil::strOr(o.value(QLatin1String("name")), {}).trimmed();
            s.icon = jsonutil::strOr(o.value(QLatin1String("stream_icon")), {});
            s.epgId = jsonutil::strOr(o.value(QLatin1String("epg_channel_id")), {});
            s.num = jsonutil::toInt(o.value(QLatin1String("num")));
            s.categoryId = jsonutil::strOr(o.value(QLatin1String("category_id")), {});
            streams.append(std::move(s));
        }
        build.push_back(static_cast<double>(clock.nsecsElapsed()) / 1e6);
    }
    printf("{\"channels\": %d, \"bytes\": %lld, \"parse_ms\": %.1f, \"build_ms\": %.1f}\n", channels, static_cast<long long>(text.size()),
           median(parse), median(build));
    return 0;
}

}  // namespace

int benchPlayer(int argc, char **argv);  // bench_player.cpp
int benchScroll(int argc, char **argv);  // bench_scroll.cpp
int benchShots(int argc, char **argv);   // bench_shots.cpp
int benchSignin(int argc, char **argv);  // bench_signin.cpp
int benchCompare(int argc, char **argv); // bench_compare.cpp
int benchDemo(int argc, char **argv);    // bench_demo.cpp
int benchProfiles(int argc, char **argv); // bench_profiles.cpp

int main(int argc, char **argv)
{
    if (argc >= 2 && qstrcmp(argv[1], "compare") == 0)
        return benchCompare(argc, argv);
    if (argc >= 2 && qstrcmp(argv[1], "json") == 0)
        return benchJson(argc >= 3 ? atoi(argv[2]) : 15000);
    if (argc >= 2 && (qstrcmp(argv[1], "watchdog") == 0 || qstrcmp(argv[1], "gpu") == 0 || qstrcmp(argv[1], "soak") == 0 || qstrcmp(argv[1], "survives") == 0
                       || qstrcmp(argv[1], "glcontext") == 0 || qstrcmp(argv[1], "zap") == 0 || qstrcmp(argv[1], "decode") == 0
                       || qstrcmp(argv[1], "mpvinfo") == 0))
        return benchPlayer(argc, argv);
    if (argc >= 2 && (qstrcmp(argv[1], "scroll") == 0 || qstrcmp(argv[1], "scrollapp") == 0 || qstrcmp(argv[1], "soakapp") == 0 || qstrcmp(argv[1], "osdapp") == 0 || qstrcmp(argv[1], "check") == 0
                       || qstrcmp(argv[1], "snap") == 0 || qstrcmp(argv[1], "multiapp") == 0))
        return benchScroll(argc, argv);
    if (argc >= 2 && qstrcmp(argv[1], "shots") == 0)
        return benchShots(argc, argv);
    if (argc >= 2 && qstrcmp(argv[1], "removeprofile") == 0)
        return benchProfiles(argc, argv);
    if (argc >= 2 && qstrcmp(argv[1], "demo") == 0)
        return benchDemo(argc, argv);
    if (argc >= 2 && qstrcmp(argv[1], "signin") == 0)
        return benchSignin(argc, argv);
    if (argc >= 2 && qstrcmp(argv[1], "updatecheck") == 0) {
        // The app's own version check against the real feed: the real TLS and redirect path, which local tests can't reach.
        try {
            const std::optional<updater::UpdateInfo> info = updater::checkForUpdate();
            puts(info ? qPrintable(QStringLiteral("newer release: ") + info->version) : "no newer release, or none published");
            return 0;
        } catch (const std::exception &e) {
            puts(qPrintable(QStringLiteral("failed: ") + QString::fromUtf8(e.what())));
            return 1;
        }
    }
    fputs("usage: iptv_bench scroll | check | shots | signin | json [channels] | watchdog URL SECS ATTEMPTS OUT | gpu URL SECS OUT | soak BASE MINUTES OUT\n", stderr);
    return 64;
}
