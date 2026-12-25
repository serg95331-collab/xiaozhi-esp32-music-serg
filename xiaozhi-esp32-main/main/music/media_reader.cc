#include <esp_heap_caps.h>
#include <esp_http_client.h>
#include <nvs.h>
#include <cctype>
#include <cstring>
#include <memory>
#include "sdkconfig.h"
#include "stream.h"

namespace music {
namespace {
struct Credentials {
    char ca[4096], cert[4096], key[4096];
    ~Credentials() {
        volatile char* p = key;
        for (size_t i = 0; i < sizeof(key); ++i)
            p[i] = 0;
    }
    bool Load() {
        nvs_handle_t h;
        if (nvs_open("music", NVS_READONLY, &h) != ESP_OK)
            return false;
        auto get = [&](const char* name, char* dest) {
            size_t size = 4096;
            return nvs_get_str(h, name, dest, &size) == ESP_OK && size > 1;
        };
        bool ok = get("ca", ca) && get("cert", cert) && get("key", key);
        nvs_close(h);
        return ok;
    }
};

esp_err_t Header(esp_http_client_event_t* evt) {
    if (evt->event_id == HTTP_EVENT_ON_HEADER && evt->header_key && evt->header_value) {
        char key[32] = {};
        size_t len = strlen(evt->header_key);
        if (len < sizeof(key)) {
            for (size_t i = 0; i < len; ++i)
                key[i] = std::tolower((unsigned char)evt->header_key[i]);
            static_cast<Headers*>(evt->user_data)->Add(key, evt->header_value);
        }
    }
    return ESP_OK;
}
}  // namespace
Result Read(const Source& s) {
    constexpr std::string_view host = CONFIG_MUSIC_HOST;
    if (host.empty() || host.size() > 253 ||
        host.find_first_not_of(
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-") != host.npos)
        return {"DENIED"};
    if (heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT) < 32768)
        return {"NO_MEMORY"};
    std::unique_ptr<Credentials> creds(new (std::nothrow) Credentials);
    if (!creds)
        return {"NO_MEMORY"};
    if (!creds->Load())
        return {"DENIED"};
    auto url = "https://" + std::string(host) + "/v1/playbacks/" + s.playback +
               "/audio?start_ms=" + std::to_string(s.start);
    Headers headers{s.start, (s.duration - s.start) * 32};
    esp_http_client_config_t cfg{};
    cfg.url = url.c_str();
    cfg.cert_pem = creds->ca;
    cfg.client_cert_pem = creds->cert;
    cfg.client_key_pem = creds->key;
    cfg.disable_auto_redirect = true;
    cfg.timeout_ms = 5000;
    cfg.event_handler = Header;
    cfg.user_data = &headers;
    auto client = esp_http_client_init(&cfg);
    if (!client)
        return {"NO_MEMORY"};
    struct Cleanup {
        esp_http_client_handle_t client;
        ~Cleanup() { esp_http_client_cleanup(client); }
    } cleanup{client};
    if (!Current(s.ticket))
        return {};
    auto opened = esp_http_client_open(client, 0);
    if (opened != ESP_OK) {
        int tls = 0, flags = 0;
        esp_http_client_get_and_clear_last_tls_error(client, &tls, &flags);
        if (flags)
            return {"DENIED"};
        return {opened == ESP_ERR_NO_MEM ? "NO_MEMORY" : "NETWORK"};
    }
    if (!Current(s.ticket))
        return {};
    esp_http_client_set_timeout_ms(client, 3000);
    auto size = esp_http_client_fetch_headers(client);
    if (size < 0 && esp_http_client_get_status_code(client) <= 0)
        return {"NETWORK"};
    auto result = headers.Validate(esp_http_client_get_status_code(client), size);
    if (result.error)
        return result;
    if (esp_http_client_is_chunked_response(client))
        return {"BAD_STREAM"};
    return Receive(s, [client](uint8_t* data, int len) {
        return esp_http_client_read(client, reinterpret_cast<char*>(data), len);
    });
}
}  // namespace music
