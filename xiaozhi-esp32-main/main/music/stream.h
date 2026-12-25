#pragma once
#include <charconv>
#include <string_view>
#include "music.h"

namespace music {
struct Headers {
    int start, length;
    unsigned seen = 0;
    int retry = 0;
    bool bad = false;

    void Check(unsigned bit, bool valid) {
        if ((seen & bit) || !valid)
            bad = true;
        seen |= bit;
    }
    void Add(std::string_view name, std::string_view value) {
        if (name == "content-type")
            Check(1, value == "application/octet-stream");
        if (name == "x-audio-profile")
            Check(2, value == Profile);
        if (name == "x-start-ms")
            Check(4, value == std::to_string(start));
        if (name == "content-length")
            Check(8, value == std::to_string(length));
        if (name == "transfer-encoding" || name == "content-encoding")
            bad = true;
        if (name == "retry-after") {
            auto end = value.data() + value.size();
            auto r = std::from_chars(value.data(), end, retry);
            if (r.ec != std::errc{} || r.ptr != end || retry < 0)
                retry = 60;
        }
    }
    Result Validate(int status, int64_t size) const {
        if (status == 401 || status == 403)
            return {"DENIED"};
        if (status == 410)
            return {"EXPIRED"};
        if (status == 404)
            return {"NOT_FOUND"};
        if (status == 416)
            return {"BAD_POSITION"};
        if (status == 429 || (status >= 500 && status < 600))
            return {"NETWORK", retry};
        if (status <= 0)
            return {"NETWORK"};
        if (status != 200 || bad || seen != 15 || size != length)
            return {"BAD_STREAM"};
        return {};
    }
};

template <class Reader>
Result Receive(const Source& source, Reader read) {
    Frame frame;
    for (int ms = source.start; ms < source.duration; ms += 20) {
        int used = 0;
        while (used < 640) {
            if (!Current(source.ticket))
                return {};
            int n = read(frame.data() + used, 640 - used);
            if (n <= 0)
                return {"NETWORK"};
            used += n;
        }
        if (!Push(source.ticket, frame))
            return {};
    }
    return {};
}
}  // namespace music
