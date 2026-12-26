#include "jamendo.h"
#include <esp_crt_bundle.h>
#include <esp_http_client.h>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <nvs.h>
#include <unistd.h>
#include <cstring>

namespace music::jamendo {
namespace {
bool Load(char (&id)[9]) {
    nvs_handle_t h;
    if (nvs_open("jamendo", NVS_READONLY, &h) != ESP_OK) return false;
    size_t size = sizeof(id);
    auto err = nvs_get_str(h, "client_id", id, &size);
    nvs_close(h);
    return err == ESP_OK && size == 9 && ClientId(id);
}

void Provision(void*) {
    ESP_LOGI("Jamendo", "USB setup ready");
    char line[16]{};
    size_t used = 0;
    auto deadline = esp_timer_get_time() + 60000000;
    while (esp_timer_get_time() < deadline) {
        char c;
        if (read(STDIN_FILENO, &c, 1) != 1) {
            vTaskDelay(pdMS_TO_TICKS(30));
            continue;
        }
        if (c != '\n' && c != '\r') {
            if (used < sizeof(line)) line[used++] = c;
            continue;
        }
        bool valid = used == 11 && !memcmp(line, "JM:", 3) && ClientId({line+3, 8});
        used = 0;
        if (!valid) continue;
        line[11] = 0;
        nvs_handle_t h;
        if (nvs_open("jamendo", NVS_READWRITE, &h) == ESP_OK) {
            bool ok = nvs_set_str(h, "client_id", line+3) == ESP_OK && nvs_commit(h) == ESP_OK;
            nvs_close(h);
            char id[9]{};
            if (ok && Load(id)) {
                ESP_LOGI("Jamendo", "USB setup saved");
                break;
            }
        }
        ESP_LOGW("Jamendo", "USB setup failed");
        break;
    }
    vTaskDelete(nullptr);
}
}  // namespace

void Setup() {
    char id[9]{};
    if (Load(id)) {
        ESP_LOGI("Jamendo", "Search configured");
        return;
    }
#if CONFIG_ESP_CONSOLE_UART
    if (xTaskCreate(Provision, "jam-setup", 5120, nullptr, 2, nullptr) != pdPASS)
        ESP_LOGW("Jamendo", "Setup task unavailable");
#endif
}

Response Search(const std::string& query, const std::string& artist) {
    char id[9]{};
    if (!Load(id)) return Error("NOT_CONFIGURED");
    if (heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT) < 40000)
        return Error("NO_MEMORY");
    std::string url = std::string("https://api.jamendo.com/v3.0/tracks/?format=json&limit=3&client_id=")
        + id + "&search=" + Encode(artist.empty() ? query : query + " " + artist);
    esp_http_client_config_t cfg{};
    cfg.url = url.c_str();
    cfg.crt_bundle_attach = esp_crt_bundle_attach;
    cfg.disable_auto_redirect = true;
    cfg.timeout_ms = 6500;
    cfg.buffer_size_tx = 1536;
    auto client = esp_http_client_init(&cfg);
    if (!client) return Error("NO_MEMORY");
    struct Cleanup {
        esp_http_client_handle_t client;
        ~Cleanup() { esp_http_client_cleanup(client); }
    } cleanup{client};
    esp_http_client_set_header(client, "Accept-Encoding", "identity");
    auto deadline = esp_timer_get_time() + 9000000;
    if (esp_http_client_open(client, 0) != ESP_OK) return Error("NETWORK");
    auto length = esp_http_client_fetch_headers(client);
    int status = esp_http_client_get_status_code(client);
    ESP_LOGI("Jamendo", "Search HTTP %d", status);
    if (status == 401 || status == 403) return Error("DENIED");
    if (status == 429) return Error("BUSY");
    if (status != 200) return Error("NETWORK");
    constexpr int cap = 32768;
    if (length > cap) return Error("BAD_RESPONSE");
    std::unique_ptr<char, decltype(&free)> data(static_cast<char*>(
        heap_caps_malloc(cap + 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)), free);
    if (!data) return Error("NO_MEMORY");
    int used = 0;
    // fetch_headers can already have received the whole body in its internal cache.
    while (true) {
        if (esp_timer_get_time() >= deadline) return Error("NETWORK");
        int n = esp_http_client_read(client, data.get()+used, std::min(1024, cap+1-used));
        if (n < 0) return Error("NETWORK");
        if (n == 0) break;
        used += n;
        if (used > cap) return Error("BAD_RESPONSE");
    }
    if (!esp_http_client_is_complete_data_received(client) || !used)
        return Error("NETWORK");
    auto result = Parse(data.get(), used);
    ESP_LOGI("Jamendo", "Search %s", result.error ? "failed" : "complete");
    return result;
}
}  // namespace music::jamendo
