#pragma once
#include <string_view>

namespace music {
struct Station {
    const char *id, *title, *url;
    bool aac;
};
inline constexpr Station stations[] = {
    {"ST001", "Дорожное радио", "https://dorognoe.hostingradio.ru/dorognoe", false},
    {"ST002", "Европа Плюс", "https://ep256.hostingradio.ru:8052/europaplus256.mp3", false},
    {"ST003", "Русское Радио", "https://rusradio.hostingradio.ru/rusradio96.aacp", true},
    {"ST007", "Радио Шансон", "https://chanson.hostingradio.ru:8041/chanson256.mp3", false},
    {"ST009", "Радио Монте-Карло", "https://montecarlo.hostingradio.ru/montecarlo96.aacp", true},
    {"ST011", "Хит FM", "https://hitfm.hostingradio.ru/hitfm128.mp3", false},
    {"ST012", "Наше Радио", "https://nashe.streamr.ru/nashe-128.mp3", false},
    {"ST013", "Юмор FM", "https://gpm.hostingradio.ru/gpm-humorfm495.aacp", true},
    {"ST014", "DFM", "https://dfm.hostingradio.ru/dfm96.aacp", true},
    {"ST015", "Радио 7 на семи холмах", "https://radio7.hostingradio.ru:8040/radio7256.mp3", false},
    {"ST016", "Радио ULTRA", "https://nashe2.hostingradio.ru/ultra-128.mp3", false},
    {"ST017", "Русский Рок", "https://amg003.amgradio.ru/rusrock.aacp", true},
    {"ST018", "Радио Джаз", "https://jazz.streamr.ru/jazz-128.mp3", false},
    {"ST019", "Instrumental Jazz", "https://jfm1.hostingradio.ru:14536/ijstream.mp3", false},
    {"ST024", "DFM Trance", "https://dfm-trance.hostingradio.ru/trance96.aacp", true},
    {"ST026", "Relax FM Nature", "https://pub0101.101.ru/stream/trust/mp3/128/263", false},
    {"ST029", "Radio Record Synthwave", "https://radiorecord.hostingradio.ru/synth96.aacp", true},
    {"ST030", "Радио Ретроклуб", "https://retroclub.hostingradio.ru/retroclub128.aacp", true},
};
inline constexpr const Station* FindStation(std::string_view id) {
    for (const auto& station : stations)
        if (station.id == id)
            return &station;
    return nullptr;
}
}  // namespace music
