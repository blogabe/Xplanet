#pragma once
#include "wallpaper_format.hpp"

namespace xp {
enum class Verb { apply, restore, help, list };
struct Options {
    Verb verb{Verb::help};
    bool commit{};
    std::wstring monitor, cache, frame;
};

inline Options options(const std::vector<std::wstring>& args) {
    Options out;
    if (args == std::vector<std::wstring>{L"--help"}) return out;
    if (args == std::vector<std::wstring>{L"--list-monitors"}) {
        out.verb = Verb::list;
        return out;
    }
    if (args.empty() || (args.front() != L"--apply" && args.front() != L"--restore")) {
        throw Failure("pass --help for the apply/restore syntax");
    }
    out.verb = args.front() == L"--apply" ? Verb::apply : Verb::restore;
    for (std::size_t i = 1; i < args.size(); ++i) {
        const auto& key = args[i];
        if (key == L"--commit" && !out.commit) { out.commit = true; continue; }
        auto* dest = key == L"--monitor" ? &out.monitor : key == L"--cache" ? &out.cache
                   : key == L"--frame" && out.verb == Verb::apply ? &out.frame : nullptr;
        if (!dest || !dest->empty() || i + 1 == args.size() ||
            args[i + 1].rfind(L"--", 0) == 0 || !valid_string(args[i + 1])) {
            throw Failure("unknown, repeated, or incomplete option");
        }
        *dest = args[++i];
    }
    if (out.monitor.empty() || out.monitor == L"*" || out.cache.empty() ||
        (out.verb == Verb::apply && out.frame.empty())) {
        throw Failure("one exact monitor device path and cache are required; apply also requires a frame");
    }
    return out;
}
} // namespace xp
