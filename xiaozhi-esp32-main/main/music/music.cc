#include "music.h"
#include "stations.h"
#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <string_view>
#ifdef ESP_PLATFORM
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_random.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include "sdkconfig.h"
#else
#include <thread>
#endif

namespace music {
namespace {
using namespace std::chrono;
using Clock = steady_clock;
constexpr int capacity = CONFIG_MUSIC_BLOCKS;
enum State { stopped, pending, buffering, playing, interrupted, paused, ended, failed };
constexpr const char* names[] = {"stopped",     "pending", "buffering", "playing",
                                 "interrupted", "paused",  "ended",     "error"};
struct Entry {
    Command cmd;
    Clock::time_point until;
};
std::array<Entry, 8> cache;
unsigned cursor = 0;
std::mutex mu;
std::condition_variable cv;
State state = stopped;
std::string playback, track, last;
const Station* live = nullptr;
int pos = 0, duration = 0, retries = 0;
const char* error = nullptr;
uint32_t generation = 1;
bool running = false, requested = false, streaming = false;
Frame* ring = nullptr;
int front = 0, count = 0;
int previous = 0;

void Cancel(State next) {
    if (!++generation)
        ++generation;
    requested = streaming = false;
    front = count = 0;
    previous = 0;
    if (next != buffering) {
        free(ring);
        ring = nullptr;
    }
    state = next;
    cv.notify_all();
}
void Clear() {
    Cancel(stopped);
    playback.clear();
    live = nullptr;
    track.clear();
    last.clear();
    error = nullptr;
    pos = duration = 0;
}
void Fail(const char* code) {
#ifdef ESP_PLATFORM
    ESP_LOGW("Music", "Playback error: %s", code);
#endif
    Cancel(failed);
    error = code;
}
std::string Quote(const std::string& id) {
    // All these fields are restricted to ASCII identifiers at the MCP boundary.
    return id.empty() ? "null" : "\"" + id + "\"";
}
std::string Fields(std::string_view code) {
    return "\"code\":\"" + std::string(code) +
           "\",\"retryable\":" + ((code == "NETWORK" || code == "BUSY") ? "true" : "false");
}
Response Reject(const char* code) { return {"{\"ok\":false," + Fields(code) + "}", true}; }
Response Ack(const Command& c) {
    return {"{\"ok\":true,\"accepted\":true,\"request_id\":" + Quote(c.request) +
            ",\"playback_id\":" + Quote(c.playback) + "}"};
}

// One owner for HTTP. New requests coalesce while the old socket unwinds.
void Worker() {
    std::unique_lock lock(mu);
    while (requested) {
        requested = false;
        Source s{generation, playback, pos, duration, live};
        lock.unlock();
        auto r = s.station ? ReadRadio(s) : Read(s);
        lock.lock();
        if (generation != s.ticket)
            continue;
        if (!r.error)
            break;
        if (std::string_view(r.error) != "NETWORK" || retries >= 3 || r.retry_after > 10) {
            Fail(r.error);
            break;
        }
        Cancel(buffering);
        auto token = generation;
        int delay = std::max(1 << retries++, r.retry_after) * 1000;
#ifdef ESP_PLATFORM
        delay += esp_random() % 251;
#endif
        if (!cv.wait_for(lock, milliseconds(delay), [=] { return token != generation; }))
            requested = true;
    }
    running = false;
}

void Start() {
    if (!ring) {
#ifdef ESP_PLATFORM
        ring = static_cast<Frame*>(
            heap_caps_malloc(sizeof(Frame) * capacity, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
#else
        ring = static_cast<Frame*>(malloc(sizeof(Frame) * capacity));
#endif
        if (!ring)
            return Fail("NO_MEMORY");
    }
    state = buffering;
    requested = true;
    if (running)
        return;
    running = true;
#ifdef ESP_PLATFORM
    if (xTaskCreate(
            [](void*) {
                Worker();
                vTaskDelete(nullptr);
            },
            "music", 16384, nullptr, 3, nullptr) != pdPASS) {
        running = false;
        Fail("NO_MEMORY");
    }
#else
    std::thread(Worker).detach();
#endif
}
}  // namespace

Response Execute(const Command& c) {
    std::lock_guard lock(mu);
    if (c.op == "status") {
        return {"{\"ok\":true,\"state\":\"" + std::string(names[state]) +
                "\",\"playback_id\":" + Quote(playback) + ",\"track_id\":" + Quote(track) +
                ",\"position_ms\":" + std::to_string(pos) + ",\"duration_ms\":" +
                std::to_string(duration) + ",\"last_request_id\":" + Quote(last) +
                ",\"error\":" + (error ? "{" + Fields(error) + "}" : "null") + "}"};
    }
    auto now = Clock::now();
    for (const auto& e : cache)
        if (e.until > now && e.cmd.request == c.request)
            return e.cmd == c ? Ack(c) : Reject("CONFLICT");
    if (c.op == "play" || c.op == "radio") {
        const auto* station = c.op == "radio" ? FindStation(c.track) : nullptr;
        if (c.op == "radio" && !station)
            return Reject("NOT_FOUND");
        Cancel(pending);
        live = station;
        playback = c.playback;
        track = c.track;
        pos = c.start;
        duration = live ? 0 : c.duration;
        retries = 0;
        error = nullptr;
    } else if (playback.empty() || playback != c.playback)
        return Reject("STALE_SESSION");
    else if (c.op == "stop")
        Clear();
    else if (c.op == "pause" && state >= pending && state <= paused)
        Cancel(paused);
    else if (c.op == "resume" && (state == paused || state == interrupted)) {
        retries = 0;
        Cancel(pending);
    } else
        return Reject("BAD_STATE");
    if (state != stopped)
        last = c.request;
    cache[cursor++ % cache.size()] = {c, now + seconds(60)};
    return Ack(c);
}

void Stop() {
    std::lock_guard lock(mu);
    Clear();
}
void Interrupt(bool include_pending) {
    std::lock_guard lock(mu);
    if (state == playing || state == buffering || (include_pending && state == pending))
        Cancel(interrupted);
}
bool Active() {
    std::lock_guard lock(mu);
    return running || (state >= pending && state <= playing);
}
bool Pending() {
    std::lock_guard lock(mu);
    return state == pending;
}
bool Current(uint32_t ticket) {
    std::lock_guard lock(mu);
    return ticket == generation;
}
bool Push(uint32_t ticket, const Frame& frame) {
    std::unique_lock lock(mu);
    cv.wait(lock, [=] { return generation != ticket || count < capacity; });
    if (generation != ticket)
        return false;
    ring[(front + count) % capacity] = frame;
    ++count;
    return true;
}
uint32_t Prepare(std::vector<int16_t>& pcm, int rate, int channels, bool drained) {
    std::lock_guard lock(mu);
    if (state == pending && drained) {
#ifdef ESP_PLATFORM
        if (heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT) < 12288 ||
            heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT) < 45056) {
            Fail("NO_MEMORY");
            return 0;
        }
#endif
        if (channels != 1 || (rate != 16000 && rate != 24000 && rate != 32000 && rate != 48000))
            Fail("BAD_STREAM");
        else {
            pcm.resize(rate / 50);
            Start();
        }
    }
    if (state != playing && state != buffering)
        return 0;
    if (!count) {
        streaming = false;
        state = buffering;
        return 0;
    }
    if (!streaming && count < (live ? std::min(15, capacity) : std::min(10, (duration - pos) / 20)))
        return 0;
    streaming = true;
    auto& frame = ring[front];
    // Integer linear interpolation, preserving the last sample across block boundaries.
    int n = rate / 50;
    for (int i = 0; i < n; ++i) {
        int x = (i + 1) * 320;
        int j = x / n, frac = x % n;
        auto sample = [&](int k) -> int {
            if (!k)
                return previous;
            int b = 2 * (k - 1);
            return static_cast<int16_t>(frame[b] | (frame[b + 1] << 8));
        };
        int a = sample(j);
        pcm[i] = frac ? (a * (n - frac) + sample(j + 1) * frac) / n : a;
    }
    previous = pcm.back();
    front = (front + 1) % capacity;
    --count;
    cv.notify_one();
    return generation;
}
void Complete(uint32_t ticket) {
    std::lock_guard lock(mu);
    if (ticket != generation)
        return;
#ifdef ESP_PLATFORM
    if (state == buffering)
        ESP_LOGI("Music", "Output started at %d ms", pos);
    if (pos + 20 == duration)
        ESP_LOGI("Music", "Output complete: %d ms", duration);
#endif
    if (pos < 2147483620)
        pos += 20;
    if (live && pos % 60000 == 0)
        retries = 0;
    if (pos == duration)
        Cancel(ended);
    else
        state = playing;
}
}  // namespace music
