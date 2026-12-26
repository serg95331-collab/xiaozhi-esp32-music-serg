#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <thread>
#include "music_tools.h"
#include "stream.h"
#include "stations.h"
#include "jamendo.h"
music::Result music::ReadRadio(const Source& s) {
    assert(s.station && s.duration == 0);
    Frame silence{};
    while (Push(s.ticket, silence)) {}
    return {};
}
using namespace music;
using namespace std::chrono_literals;
std::atomic<int> readers{}, calls{};
std::atomic<bool> drop_once{};
std::string fixture;
std::array<uint8_t, 1920> audio;
Result music::Read(const Source& s) {
    ++readers;
    ++calls;
    struct Scope {
        ~Scope() { --readers; }
    } scope;
    if (s.playback == "offline")
        return {"NETWORK", 20};
    if (s.playback == "missing")
        return {"NOT_FOUND"};
    if (drop_once.exchange(false))
        return {"NETWORK"};
    int offset = 0;
    return Receive(s, [&](uint8_t* p, int n) {
        if (!fixture.empty()) {
            assert(s.duration == 40 && (s.start == 0 || s.start == 20));
            memcpy(p, audio.data() + (s.start ? 1280 : 0) + offset, n);
            offset += n;
            return n;
        }
        if (s.playback == "broken" && offset > 350)
            return 0;
        n = std::min(n, 17);
        for (int i = 0; i < n; ++i)
            p[i] = ((offset++ / 2) % 2) ? 0xff : 0;
        return n;
    });
}
std::string status() { return Execute({"status"}).json; }
void check(std::string term) { assert(status().find(term) != std::string::npos); }
std::vector<int16_t> pcm;
unsigned next(int rate = 24000) {
    for (int i = 0; i < 2000; ++i) {
        if (auto t = Prepare(pcm, rate, 1, true))
            return t;
        std::this_thread::sleep_for(1ms);
    }
    assert(false);
    return 0;
}
void wait_idle() {
    for (int i = 0; Active() && i < 2000; ++i)
        std::this_thread::sleep_for(1ms);
    assert(!Active() && readers == 0);
}
int main(int argc, char**) {
    if (argc == 2) {
        char line[4096];
        assert(fgets(line, sizeof(line), stdin));
        assert(fread(audio.data(), 1, audio.size(), stdin) == audio.size());
        auto args = cJSON_Parse(line);
        assert(Valid("self.music.play", args));
        auto field = [&](const char* k) { return cJSON_GetObjectItemCaseSensitive(args, k); };
        fixture = field("playback_id")->valuestring;
        Command cmd{"play",
                    field("request_id")->valuestring,
                    fixture,
                    field("track_id")->valuestring,
                    field("title")->valuestring,
                    field("artist")->valuestring,
                    field("duration_ms")->valueint};
        cJSON_Delete(args);
        assert(!Execute(cmd).error);
        Complete(next(16000));
        assert(pcm.back() == 0x3412);
        assert(!Execute({"pause", "pause1", fixture}).error);
        check("paused");
        assert(!Execute({"resume", "resume1", fixture}).error);
        Complete(next(16000));
        assert(pcm.front() == 0x3412 && pcm.back() == 0);
        wait_idle();
        check("ended");
        assert(!Execute({"stop", "stop1", fixture}).error);
        check("stopped");
        return 0;
    }
    auto jam_valid = [](const char* raw) {
        auto obj = cJSON_Parse(raw);
        bool ok = Valid("self.music.jamendo", obj);
        cJSON_Delete(obj);
        return ok;
    };
    assert(jam_valid(R"({"query":"Sunrise","artist":"Makis Hager"})"));
    assert(jam_valid(R"({"query":"Тест"})"));
    for (auto raw : {R"({"query":"   "})", R"({"artist":"X"})", R"({"query":3})",
                     R"({"query":"http://example.com"})", R"({"query":"x","query":"y"})",
                     R"({"query":"x","client_id":"foo"})"})
        assert(!jam_valid(raw));
    assert(jamendo::Encode("A &Б") == "A%20%26%D0%91");
    assert(jamendo::ClientId("abcdef12") && !jamendo::ClientId("abcdef1/"));
    auto parse = [](std::string s) { return jamendo::Parse(s.data(), s.size()); };
    auto jam = parse(R"({"headers":{"status":"success"},"results":[{"id":"32","name":"A","artist_name":"B","audio":"secret"}]})");
    assert(!jam.error && jam.json.find("secret") == jam.json.npos &&
           jam.json.find("jamendo.com/track/32") != jam.json.npos &&
           jam.json.find("\"playable\":false") != jam.json.npos);
    assert(!parse(R"({"headers":{"status":"success"},"results":[]})").error);
    assert(parse(R"({"headers":{"status":"failed"}})").error);
    assert(parse(R"({"headers":{"status":"success"},"results":[{}]})").error);
    assert(parse("{").error);
    puts("PASS Jamendo MCP, encoding, metadata only, malformed and empty responses");
    auto radio_valid = [](const char* raw) {
        auto obj = cJSON_Parse(raw);
        bool ok = Valid("self.music.radio", obj);
        cJSON_Delete(obj);
        return ok;
    };
    for (auto& st : stations) {
        assert(FindStation(st.id) == &st);
        std::string_view url = st.url;
        assert(url.starts_with("https://") && url.find_first_of("?#@") == url.npos);
        assert(radio_valid(("{\"station\":\"" + std::string(st.id) + "\"}").c_str()));
    }
    for (auto raw : {R"({})", R"({"station":"ST000"})", R"({"station":2})",
                     R"({"station":"ST002","url":"x"})", R"({"station":"ST002","station":"ST003"})",
                     R"({"station":"https://example.invalid"})"})
        assert(!radio_valid(raw));
    assert(!Execute({"radio", "live1", "live1", "ST002"}).error);
    Complete(next());
    check("playing");
    assert(!Execute({"radio", "live2", "live2", "ST003"}).error);
    Complete(next());
    check("ST003");
    Interrupt();
    check("interrupted");
    assert(!Execute({"resume", "continue", "live2"}).error);
    Complete(next());
    assert(!Execute({"pause", "hold", "live2"}).error);
    check("paused");
    assert(!Execute({"stop", "off", "live2"}).error);
    wait_idle();
    assert(calls == 0);
    puts("PASS independent radio catalog, validation, switch, interrupt, resume, pause, stop");
    auto valid = [](const char* raw) {
        auto obj = cJSON_Parse(raw);
        bool ok = Valid("self.music.play", obj);
        cJSON_Delete(obj);
        return ok;
    };
    std::string base =
        R"({"request_id":"r","playback_id":"p","track_id":"t","title":"tone","profile":"pcm16le_16000_mono_v1","duration_ms":40)";
    assert(valid((base + "}").c_str()));
    for (auto extra :
         {R"(,"url":"https://example.invalid")", R"(,"title":"dup")", R"(,"start_ms":20.1)",
          R"(,"start_ms":40)", R"(,"start_ms":"0")", R"(,"artist":"\n")"})
        assert(!valid((base + extra + "}").c_str()));
    for (auto field : {"tone", "pcm16le_16000_mono_v1", "p"}) {
        auto copy = base;
        copy.replace(copy.find("\"" + std::string(field) + "\"") + 1, strlen(field),
                     field == std::string("tone") ? "" : "../");
        assert(!valid((copy + "}").c_str()));
    }
    Headers h{0, 640};
    h.Add("content-length", "640");
    h.Add("content-type", "application/octet-stream");
    h.Add("x-start-ms", "0");
    h.Add("x-audio-profile", Profile);
    assert(!h.Validate(200, 640).error && h.Validate(302, 640).error);
    assert(h.Validate(200, 639).error);
    assert(std::string(h.Validate(403, 0).error) == "DENIED");
    assert(std::string(h.Validate(410, 0).error) == "EXPIRED");
    auto compressed = h;
    compressed.Add("content-encoding", "gzip");
    assert(compressed.Validate(200, 640).error);
    auto chunked = h;
    chunked.Add("transfer-encoding", "chunked");
    assert(chunked.Validate(200, 640).error);
    h.Add("content-length", "640");
    assert(h.Validate(200, 640).error);
    Command play{"play", "r", "local", "t", "tone", "", 1200};
    check("stopped");
    assert(!Execute(play).error);
    assert(!Prepare(pcm, 24000, 1, false));
    check("pending");
    assert(Pending());
    Interrupt();
    check("pending");
    assert(Pending());
    Interrupt(true);
    check("interrupted");
    assert(!Pending());
    assert(!Execute({"resume", "user_resume", "local"}).error);
    assert(Pending());
    auto t = next();
    assert(!Pending());
    assert(pcm.size() == 480 && pcm.back() == -1);
    Complete(t);
    check("playing");
    Interrupt();
    check("interrupted");
    assert(!Execute(play).error);
    check("interrupted");
    assert(Execute({"pause", "r", "local"}).error);
    assert(Execute({"pause", "q", "wrong"}).error);
    assert(!Execute({"resume", "rr", "local"}).error);
    t = next(16000);
    assert(pcm.size() == 320 && pcm[1] == -1);
    assert(!Execute({"pause", "rp", "local"}).error);
    Complete(t);
    check("paused");
    check("\"position_ms\":20");
    assert(!Execute({"stop", "rs", "local"}).error);
    assert(!Execute({"stop", "rs", "local"}).error);
    wait_idle();
    for (int i = 0; i < 100; i++) {
        play.request = "p" + std::to_string(i);
        Execute(play);
        auto ticket = next();
        assert(!Execute({"stop", "s" + std::to_string(i), "local"}).error);
        Complete(ticket);
        check("stopped");
        wait_idle();
    }
    play.request = "replace";
    Execute(play);
    auto old = next();
    play.request = "replacement";
    play.start = 1180;
    Execute(play);
    Complete(old);
    check("pending");
    check("\"position_ms\":1180");
    Complete(next());
    check("ended");
    wait_idle();
    play.start = 0;
    play.request = "unsupported";
    Execute(play);
    assert(!Prepare(pcm, 22050, 1, true));
    check("BAD_STREAM");
    wait_idle();
    play.duration = 40;
    play.request = "short";
    Execute(play);
    Complete(next());
    Complete(next());
    wait_idle();
    check("ended");
    for (auto id : {"offline", "missing"}) {
        play.request = play.playback = id;
        Execute(play);
        Prepare(pcm, 16000, 1, true);
        wait_idle();
        check(id == std::string("offline") ? "NETWORK" : "NOT_FOUND");
    }
    play.request = play.playback = "broken";
    Execute(play);
    int before = calls;
    Prepare(pcm, 16000, 1, true);
    std::this_thread::sleep_for(10ms);
    Stop();
    wait_idle();
    assert(calls == before + 1);
    play.request = "retry";
    before = calls;
    Execute(play);
    Prepare(pcm, 16000, 1, true);
    for (int i = 0; i < 1000 && Active(); ++i)
        std::this_thread::sleep_for(10ms);
    wait_idle();
    check("NETWORK");
    assert(calls == before + 4);
    play.request = play.playback = "recovered";
    drop_once = true;
    before = calls;
    assert(!Execute(play).error);
    Complete(next());
    Complete(next());
    wait_idle();
    check("ended");
    assert(calls == before + 2);
    play.request = play.playback = "hour";
    play.duration = 3600000;
    assert(!Execute(play).error);
    for (int i = 0; i < 180000; ++i)
        Complete(next());
    wait_idle();
    check("ended");
    check("\"position_ms\":3600000");
    puts(
        "PASS MCP validation, retry budget, headers, PCM fragments, priority, pause/resume, dedup, "
        "100 stops, EOF, errors, cancel");
}
