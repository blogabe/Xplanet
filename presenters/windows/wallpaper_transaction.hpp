#pragma once

#include <algorithm>
#include <cstdint>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace xp {
constexpr int original_slot = -1;
constexpr int no_pending = -2;
constexpr std::size_t max_frame_bytes = 64U * 1024U * 1024U;
using Bytes = std::vector<unsigned char>;
struct Failure : std::runtime_error { using std::runtime_error::runtime_error; };

struct Monitor {
    bool attached{};
    std::wstring path;
};
inline bool operator==(const Monitor& a, const Monitor& b) {
    return a.attached == b.attached && a.path == b.path;
}

enum class WallpaperMode { unknown, picture, spotlight, other };

inline void require_static_picture(bool enabled_local, WallpaperMode mode) {
    if (!enabled_local || mode != WallpaperMode::picture) {
        throw Failure("requires a verified static Picture desktop; Spotlight and unknown modes are refused");
    }
}

struct Snapshot {
    bool enabled_local{};
    WallpaperMode wallpaper_mode{WallpaperMode::unknown};
    std::map<std::wstring, Monitor> monitors;
};

struct Receipt {
    std::wstring id;
    std::wstring original;
    int active{original_slot};
    int pending{no_pending};
    std::uint64_t other_state{};
};

struct Desktop {
    virtual ~Desktop() = default;
    virtual Snapshot inspect() = 0;
    virtual bool same_file(const std::wstring&, const std::wstring&) = 0;
    virtual bool readable(const std::wstring&) = 0;
    virtual void set(const std::wstring& id, const std::wstring& path) = 0;
};

struct Cache {
    virtual ~Cache() = default;
    virtual std::optional<Receipt> load() = 0;
    virtual void save(const Receipt&) = 0;
    virtual std::wstring slot(int) const = 0;
    virtual bool matches(int, const Bytes&) = 0;
    virtual void stage(int, const Bytes&) = 0;
};

inline std::uint64_t other_hash(const Snapshot& snap, const std::wstring& selected) {
    std::uint64_t result = 14695981039346656037ULL;
    auto feed = [&](const std::wstring& str) {
        for (wchar_t c : str) {
            const auto n = static_cast<std::uint32_t>(c);
            for (unsigned bits = 0; bits < 32; bits += 8) {
                result ^= static_cast<unsigned char>(n >> bits);
                result *= 1099511628211ULL;
            }
        }
        result ^= 0xff;
        result *= 1099511628211ULL;
    };
    for (const auto& entry : snap.monitors) {
        if (entry.first == selected) continue;
        feed(entry.first);
        feed(entry.second.path);
        feed(entry.second.attached ? L"attached" : L"detached");
    }
    return result;
}

inline bool valid_slot(int i) { return i >= original_slot && i <= 1; }
inline std::wstring file_for(const Receipt& receipt, const Cache& cache, int i) {
    if (!valid_slot(i)) throw Failure("invalid slot");
    return i == original_slot ? receipt.original : cache.slot(i);
}
inline const Monitor& target(const Snapshot& snap, const std::wstring& id) {
    require_static_picture(snap.enabled_local, snap.wallpaper_mode);
    if (snap.monitors.empty() || snap.monitors.size() > 128) {
        throw Failure("requires a bounded list of attached wallpaper monitors");
    }
    const auto it = snap.monitors.find(id);
    if (id.empty() || it == snap.monitors.end() || !it->second.attached) {
        throw Failure("requested monitor is not attached; no all-monitor fallback");
    }
    for (const auto& entry : snap.monitors) {
        if (entry.first.empty() || entry.second.path.empty()) {
            throw Failure("wallpaper references are incomplete; no files changed");
        }
    }
    return it->second;
}

inline bool reserved(const Receipt& receipt, Cache& cache, Desktop& desktop,
                     const Snapshot& snap, int slot) {
    auto path = cache.slot(slot);
    if (desktop.same_file(path, receipt.original)) return true;
    for (const auto& entry : snap.monitors) {
        if (desktop.same_file(path, entry.second.path)) return true;
    }
    return false;
}

enum class Outcome { unchanged, applied, restored };

// A committed call modifies exactly one monitor. Input null means restore.
// A write-ahead receipt is persisted before the native setter can run.
// No best-effort cleanup ever guesses whether a referenced file is obsolete.
inline Outcome transact(Cache& cache, Desktop& desktop, const std::wstring& id,
                        const Bytes* input) {
    if (input && (input->empty() || input->size() > max_frame_bytes)) {
        throw Failure("frame byte limit exceeded");
    }
    const auto before = desktop.inspect();
    const auto& display = target(before, id);
    auto old = cache.load();
    Receipt receipt{ id, display.path, original_slot, no_pending, 0 };
    if (old) {
        receipt = *old;
        if (receipt.id != id || receipt.original.empty() || !valid_slot(receipt.active)
            || (receipt.pending != no_pending && !valid_slot(receipt.pending))
            || receipt.pending == receipt.active) {
            throw Failure("invalid receipt or cache belongs to another monitor");
        }
    } else {
        if (!input) throw Failure("there is no saved original image to restore");
        if (desktop.same_file(receipt.original, cache.slot(0)) ||
            desktop.same_file(receipt.original, cache.slot(1))) {
            throw Failure("original image already points at a managed slot");
        }
    }
    // The original asset is never relocated or modified, and must remain
    // readable in order to preserve a credible restore path.
    if (!desktop.readable(receipt.original)) throw Failure("original image is no longer readable");

    if (receipt.pending != no_pending) {
        if (other_hash(before, id) != receipt.other_state) {
            throw Failure("other monitor state changed during an unfinished update; keep both files");
        }
        if (desktop.same_file(display.path, file_for(receipt, cache, receipt.pending))) {
            receipt.active = receipt.pending;
            receipt.pending = no_pending;
            cache.save(receipt);
        } else if (!desktop.same_file(display.path, file_for(receipt, cache, receipt.active))) {
            throw Failure("unfinished update and unknown current wallpaper; keep both files");
        } else if ((!input && receipt.pending != original_slot) ||
                   (input && (receipt.pending < 0 || !cache.matches(receipt.pending, *input)))) {
            throw Failure("unfinished update: retry exactly the staged frame or restore operation");
        }
    } else if (!desktop.same_file(display.path, file_for(receipt, cache, receipt.active))) {
        throw Failure("wallpaper changed outside Xplanet; refusing to overwrite it");
    }

    int next = original_slot;
    if (receipt.pending != no_pending) {
        next = receipt.pending;
    } else if (input) {
        if (receipt.active >= 0 && cache.matches(receipt.active, *input)) return Outcome::unchanged;
        next = receipt.active == 0 ? 1 : 0;
        if (reserved(receipt, cache, desktop, before, next)) {
            if (receipt.active == original_slot && next == 0 &&
                !reserved(receipt, cache, desktop, before, 1)) {
                next = 1;
            } else {
                throw Failure("no unreferenced wallpaper slot; nothing overwritten");
            }
        }
        cache.stage(next, *input);
    } else if (receipt.active == original_slot) {
        return Outcome::unchanged;
    }

    receipt.pending = next;
    receipt.other_state = other_hash(before, id);
    const auto destination = file_for(receipt, cache, next);
    if (!desktop.readable(destination)) throw Failure("requested wallpaper is unreadable");
    cache.save(receipt);
    const auto checked = desktop.inspect();
    target(checked, id);
    if (checked.monitors != before.monitors) {
        throw Failure("monitor state changed before publication; pending image retained");
    }
    desktop.set(id, destination);
    const auto after = desktop.inspect();
    if (other_hash(after, id) != receipt.other_state ||
        !desktop.same_file(target(after, id).path, destination)) {
        throw Failure("desktop did not confirm exactly one monitor; pending image retained");
    }
    receipt.active = next;
    receipt.pending = no_pending;
    cache.save(receipt);
    return input ? Outcome::applied : Outcome::restored;
}
} // namespace xp
