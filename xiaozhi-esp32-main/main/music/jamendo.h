#pragma once
#include <cJSON.h>
#include <memory>
#include <string>
#include <string_view>
#include "music.h"

namespace music::jamendo {
void Setup();
Response Search(const std::string& query, const std::string& artist);
inline bool ClientId(std::string_view id) {
    return id.size() == 8 && id.find_first_not_of("0123456789abcdefABCDEF") == id.npos;
}
inline std::string Encode(std::string_view s) {
    constexpr char hex[] = "0123456789ABCDEF";
    std::string out;
    for (unsigned char c : s) {
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9'))
            out += c;
        else {
            out += '%';
            out += hex[c >> 4];
            out += hex[c & 15];
        }
    }
    return out;
}
inline Response Error(const char* code) {
    return {std::string("{\"ok\":false,\"code\":\"") + code + "\"}", true};
}
inline Response Parse(const char* data, size_t size) {
    using Json = std::unique_ptr<cJSON, decltype(&cJSON_Delete)>;
    Json root(cJSON_ParseWithLength(data, size), cJSON_Delete);
    auto field = [](const cJSON* obj, const char* key) {
        auto p = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(obj, key));
        return std::string_view(p ? p : "");
    };
    auto status = field(cJSON_GetObjectItemCaseSensitive(root.get(), "headers"), "status");
    if (status != "success") return Error(status == "failed" ? "API_ERROR" : "BAD_RESPONSE");
    auto rows = cJSON_GetObjectItemCaseSensitive(root.get(), "results");
    if (!cJSON_IsArray(rows)) return Error("BAD_RESPONSE");
    Json items(cJSON_CreateArray(), cJSON_Delete);
    if (!items) return Error("NO_MEMORY");
    int count = 0;
    for (auto row = rows->child; row && count < 3; row = row->next) {
        auto title = field(row, "name"), artist = field(row, "artist_name"), id = field(row, "id");
        if (title.empty() || title.size() > 128 || artist.empty() || artist.size() > 96 ||
            id.empty() || id.size() > 16 || id.find_first_not_of("0123456789") != id.npos)
            continue;
        Json item(cJSON_CreateObject(), cJSON_Delete);
        auto page = "https://www.jamendo.com/track/" + std::string(id);
        if (!item || !cJSON_AddStringToObject(item.get(), "title", title.data()) ||
            !cJSON_AddStringToObject(item.get(), "artist", artist.data()) ||
            !cJSON_AddStringToObject(item.get(), "page", page.c_str()) ||
            !cJSON_AddItemToArray(items.get(), item.get())) return Error("NO_MEMORY");
        item.release();
        ++count;
    }
    if (!count && rows->child) return Error("BAD_RESPONSE");
    std::unique_ptr<char, decltype(&cJSON_free)> json(cJSON_PrintUnformatted(items.get()), cJSON_free);
    if (!json) return Error("NO_MEMORY");
    return {std::string("{\"ok\":true,\"source\":\"Jamendo\",\"playable\":false,\"items\":") +
            json.get() + "}"};
}
}  // namespace music::jamendo
