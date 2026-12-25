#include "music_tools.h"
#include <cstring>
#include "application.h"
#include "mcp_server.h"
#include "music.h"

namespace music {
namespace {
ToolResult Invoke(const std::string& op, const PropertyList& p) {
    Command c{op};
    if (op != "status") {
        c.request = p["request_id"].value<std::string>();
        c.playback = p["playback_id"].value<std::string>();
    }
    if (op == "play") {
        c.track = p["track_id"].value<std::string>();
        c.title = p["title"].value<std::string>();
        c.artist = p["artist"].value<std::string>();
        c.duration = p["duration_ms"].value<int>();
        c.start = p["start_ms"].value<int>();
    }
    auto state = Application::GetInstance().GetDeviceState();
    if ((op == "play" || op == "resume") &&
        (state == kDeviceStateUpgrading || state == kDeviceStateWifiConfiguring ||
         state == kDeviceStateAudioTesting))
        return std::unexpected(R"({"ok":false,"code":"BUSY","retryable":true})");
    auto result = Execute(c);
    if (result.error)
        return std::unexpected(result.json);
    return ReturnValue(result.json);
}
}  // namespace

void Register(McpServer& server) {
    for (std::string op : {"play", "pause", "resume", "stop", "status"}) {
        PropertyList p;
        if (op != "status") {
            p.AddProperty(Property("request_id", kPropertyTypeString));
            p.AddProperty(Property("playback_id", kPropertyTypeString));
        }
        if (op == "play") {
            p.AddProperty(Property("track_id", kPropertyTypeString));
            p.AddProperty(Property("title", kPropertyTypeString));
            p.AddProperty(Property("artist", kPropertyTypeString, std::string{}));
            p.AddProperty(Property("duration_ms", kPropertyTypeInteger, 20, 3600000));
            p.AddProperty(Property("profile", kPropertyTypeString));
            p.AddProperty(Property("start_ms", kPropertyTypeInteger, 0, 0, 3599980));
        }
        server.AddTool("self.music." + op,
                       op == "play"
                           ? "Play authorized pcm16le_16000_mono_v1. Times in 20 ms steps. No URLs."
                           : "Music v1: " + op,
                       p, [op](const PropertyList& args) { return Invoke(op, args); });
    }
}
}  // namespace music
