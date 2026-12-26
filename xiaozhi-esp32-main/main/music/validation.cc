#include "music.h"
#include "stations.h"
#include "music_tools.h"
namespace music {
namespace {
bool Text(std::string_view s, size_t max) {
    if (s.size() > max)
        return false;
    for (size_t i = 0; i < s.size();) {
        unsigned char b = s[i++];
        if (b < 32 || b == 127)
            return false;
        if (b < 128)
            continue;
        if (b < 194 || b > 244)
            return false;
        int n = b < 224 ? 1 : b < 240 ? 2 : 3;
        if (i + n > s.size())
            return false;
        unsigned char next = s[i];
        if ((b == 194 && next < 160) || (b == 224 && next < 160) || (b == 237 && next >= 160) ||
            (b == 240 && next < 144) || (b == 244 && next >= 144))
            return false;
        while (n--)
            if ((s[i++] & 192) != 128)
                return false;
    }
    return true;
}

}  // namespace
bool Valid(std::string_view name, const cJSON* args) {
    if (!cJSON_IsObject(args))
        return false;
    if (name == "self.music.jamendo") {
        bool query = false, artist = false;
        for (auto item = args->child; item; item = item->next) {
            if (!item->string || !cJSON_IsString(item)) return false;
            std::string_view key = item->string, value = item->valuestring;
            if (value.find_first_not_of(' ') == value.npos || value.find("://") != value.npos ||
                !Text(value, key == "query" ? 192 : 96)) return false;
            if (key == "query" && !query) query = true;
            else if (key == "artist" && !artist) artist = true;
            else return false;
        }
        return query;
    }
    if (name == "self.music.radio") {
        auto id = cJSON_GetObjectItemCaseSensitive(args, "station");
        return cJSON_IsString(id) && id == args->child && !id->next && FindStation(id->valuestring);
    }
    if (name == "self.music.status")
        return !args->child;
    bool play = name == "self.music.play";
    int duration = 0, start = 0;
    unsigned fields = 0;
    for (auto item = args->child; item; item = item->next) {
        if (++fields > 8 || !item->string)
            return false;
        std::string_view key = item->string;
        if (cJSON_GetObjectItemCaseSensitive(args, item->string) != item)
            return false;
        bool id = key == "request_id" || key == "playback_id" || (play && key == "track_id");
        if (!play && !id)
            return false;
        if (key == "duration_ms" || key == "start_ms") {
            if (!cJSON_IsNumber(item) || item->valuedouble != item->valueint ||
                item->valueint < 0 || item->valueint > 3600000 || item->valueint % 20)
                return false;
            (key == "duration_ms" ? duration : start) = item->valueint;
            continue;
        }
        if (!cJSON_IsString(item))
            return false;
        std::string_view v = item->valuestring;
        if (id) {
            if (v.empty() || v.size() > 64 ||
                v.find_first_not_of(
                    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != v.npos)
                return false;
        } else if (key == "title") {
            if (v.empty() || !Text(v, 128))
                return false;
        } else if (key == "artist") {
            if (!Text(v, 96))
                return false;
        } else if (key == "profile") {
            if (v != Profile)
                return false;
        } else
            return false;
    }
    for (auto field : {"request_id", "playback_id"})
        if (!cJSON_GetObjectItemCaseSensitive(args, field))
            return false;
    if (play)
        for (auto field : {"title", "track_id", "duration_ms", "profile"})
            if (!cJSON_GetObjectItemCaseSensitive(args, field))
                return false;
    return !play || start < duration;
}

}  // namespace music
