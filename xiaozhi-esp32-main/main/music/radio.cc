#include "music.h"
#include "stations.h"
#include <esp_aac_dec.h>
#include <esp_mp3_dec.h>
#include <esp_audio_simple_dec.h>
#include <esp_ae_rate_cvt.h>
#include <esp_crt_bundle.h>
#include <esp_heap_caps.h>
#include <esp_http_client.h>
#include <esp_log.h>
#include <strings.h>
#include <memory>

namespace music {
namespace {
struct Buffers {
    uint8_t input[1024];
    int16_t samples[4096], mono[4608];
    Frame frame;
};
struct Session {
    esp_http_client_handle_t http = nullptr;
    esp_audio_simple_dec_handle_t decoder = nullptr;
    esp_ae_rate_cvt_handle_t converter = nullptr;
    bool metadata = false;
    ~Session() {
        if (http) esp_http_client_cleanup(http);
        if (decoder) esp_audio_simple_dec_close(decoder);
        if (converter) esp_ae_rate_cvt_close(converter);
    }
};
esp_err_t Header(esp_http_client_event_t* e) {
    if (e->event_id == HTTP_EVENT_ON_HEADER && e->header_key &&
        !strcasecmp(e->header_key, "icy-metaint"))
        static_cast<Session*>(e->user_data)->metadata = true;
    return ESP_OK;
}
}  // namespace

Result ReadRadio(const Source& s) {
    const auto& st = *s.station;
    ESP_LOGI("Radio", "Connecting %s", st.id);
    Session session;
    esp_http_client_config_t cfg{};
    cfg.url = st.url;
    cfg.crt_bundle_attach = esp_crt_bundle_attach;
    cfg.disable_auto_redirect = true;
    cfg.timeout_ms = 15000;
    cfg.event_handler = Header;
    cfg.user_data = &session;
    auto client = session.http = esp_http_client_init(&cfg);
    if (!client) return {"NO_MEMORY"};
    esp_http_client_set_header(client, "Icy-MetaData", "0");
    esp_http_client_set_header(client, "Accept-Encoding", "identity");
    if (esp_http_client_open(client, 0) != ESP_OK) return {"NETWORK"};
    if (!Current(s.ticket)) return {};
    esp_http_client_fetch_headers(client);
    int status = esp_http_client_get_status_code(client);
    ESP_LOGI("Radio", "%s HTTP %d", st.id, status);
    if (status == 401 || status == 403) return {"DENIED"};
    if (status == 404) return {"NOT_FOUND"};
    if (status <= 0 || status >= 500 || status == 429) return {"NETWORK"};
    if (status != 200 || session.metadata) return {"BAD_STREAM"};
    esp_http_client_set_timeout_ms(client, 5000);

    // Register only the two frame decoders. The simple decoder parses partial frames.
    static const auto mp3 = esp_mp3_dec_register();
    static const auto aac = esp_aac_dec_register();
    if ((st.aac ? aac : mp3) != ESP_AUDIO_ERR_OK) return {"NO_MEMORY"};
    esp_aac_dec_cfg_t options = ESP_AAC_DEC_CONFIG_DEFAULT();
    options.aac_plus_enable = true;
    esp_audio_simple_dec_cfg_t dc{};
    dc.dec_type = st.aac ? ESP_AUDIO_SIMPLE_DEC_TYPE_AAC : ESP_AUDIO_SIMPLE_DEC_TYPE_MP3;
    if (st.aac) {
        dc.dec_cfg = &options;
        dc.cfg_size = sizeof(options);
    }
    if (esp_audio_simple_dec_open(&dc, &session.decoder) != ESP_AUDIO_ERR_OK)
        return {"BAD_STREAM"};
    std::unique_ptr<Buffers, decltype(&free)> b(static_cast<Buffers*>(
        heap_caps_malloc(sizeof(Buffers), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)), free);
    if (!b) return {"NO_MEMORY"};
    unsigned used = 0, empty = 0;
    uint32_t rate = 0;
    while (Current(s.ticket)) {
        int n = esp_http_client_read(client, reinterpret_cast<char*>(b->input), sizeof(b->input));
        if (n <= 0) return {"NETWORK"};
        esp_audio_simple_dec_raw_t raw{};
        raw.buffer = b->input;
        raw.len = n;
        if (++empty > 64) return {"BAD_STREAM"};
        unsigned iterations = 0;
        while (raw.len && Current(s.ticket)) {
            esp_audio_simple_dec_out_t out{};
            out.buffer = reinterpret_cast<uint8_t*>(b->samples);
            out.len = sizeof(b->samples);
            raw.consumed = 0;
            auto err = esp_audio_simple_dec_process(session.decoder, &raw, &out);
            if (err != ESP_AUDIO_ERR_OK || raw.consumed > raw.len ||
                (!raw.consumed && !out.decoded_size) || ++iterations > 128 ||
                out.decoded_size > out.len) {
                ESP_LOGW("Radio", "Decode error %d", int(err));
                return {"BAD_STREAM"};
            }
            raw.buffer += raw.consumed;
            raw.len -= raw.consumed;
            if (!out.decoded_size) continue;
            empty = 0;
            esp_audio_simple_dec_info_t info{};
            if (esp_audio_simple_dec_get_info(session.decoder, &info) != ESP_AUDIO_ERR_OK ||
                info.bits_per_sample != 16 || (info.channel != 1 && info.channel != 2) ||
                info.sample_rate < 16000 || info.sample_rate > 48000 ||
                out.decoded_size % (2 * info.channel) || (rate && info.sample_rate != rate))
                return {"BAD_STREAM"};
            if (!rate) {
                rate = info.sample_rate;
                ESP_LOGI("Radio", "%s %u Hz %d ch", st.id, unsigned(rate), info.channel);
                if (rate != 16000) {
                    esp_ae_rate_cvt_cfg_t cvt{};
                    cvt.src_rate = rate;
                    cvt.dest_rate = 16000;
                    cvt.channel = 1;
                    cvt.bits_per_sample = 16;
                    cvt.complexity = 2;
                    cvt.perf_type = ESP_AE_RATE_CVT_PERF_TYPE_MEMORY;
                    if (esp_ae_rate_cvt_open(&cvt, &session.converter) != 0) return {"NO_MEMORY"};
                }
            }
            auto* pcm = b->samples;
            uint32_t count = out.decoded_size / (2 * info.channel);
            if (info.channel == 2)
                for (unsigned i = 0; i < count; ++i)
                    pcm[i] = (pcm[2*i] + pcm[2*i+1]) / 2;
            if (session.converter) {
                uint32_t size = 0;
                if (esp_ae_rate_cvt_get_max_out_sample_num(session.converter, count, &size) ||
                    size > std::size(b->mono) ||
                    esp_ae_rate_cvt_process(session.converter, (esp_ae_sample_t)pcm, count,
                                            (esp_ae_sample_t)b->mono, &size) ||
                    size > std::size(b->mono)) return {"BAD_STREAM"};
                pcm = b->mono;
                count = size;
            }
            for (unsigned i = 0; i < count; ++i) {
                b->frame[used++] = uint8_t(pcm[i]);
                b->frame[used++] = uint8_t(uint16_t(pcm[i]) >> 8);
                if (used == b->frame.size()) {
                    if (!Push(s.ticket, b->frame)) return {};
                    used = 0;
                }
            }
        }
    }
    return {};
}
}  // namespace music
