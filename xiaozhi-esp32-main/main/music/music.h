#pragma once
#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace music {
struct Station;
constexpr char Profile[] = "pcm16le_16000_mono_v1";
using Frame = std::array<uint8_t, 640>;
struct Command {
    std::string op, request, playback, track, title, artist;
    int duration = 0, start = 0;
    bool operator==(const Command&) const = default;
};
struct Response {
    std::string json;
    bool error = false;
};
Response Execute(const Command&);
// Only a new user request supersedes pending play, not TTS for the current turn.
void Interrupt(bool include_pending = false);
void Stop();
bool Active();
bool Pending();
// Called only by AudioOutputTask. A ticket expires on every cancellation.
uint32_t Prepare(std::vector<int16_t>& pcm, int rate, int channels, bool drained);
bool Current(uint32_t ticket);
void Complete(uint32_t ticket);
struct Source {
    uint32_t ticket;
    std::string playback;
    int start, duration;
    const Station* station = nullptr;
};
bool Push(uint32_t ticket, const Frame&);
struct Result {
    const char* error = nullptr;
    int retry_after = 0;
};
Result Read(const Source&);
Result ReadRadio(const Source&);
}  // namespace music
