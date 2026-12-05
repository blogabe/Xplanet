#include "../wallpaper_cli.hpp"

#include <fstream>
#include <iostream>
#include <iterator>
#include <set>
#include <utility>

using namespace xp;

namespace {
const std::wstring selected=L"monitor-A", companion=L"monitor-B";
const std::wstring old=L"original-A", other=L"original-B";
const Bytes first{1,2,3}, second{4,5,6}, third{7,8,9};
unsigned assertions = 0;

void check(bool v) {
    ++assertions;
    if (!v) throw std::runtime_error("failed assertion " + std::to_string(assertions));
}

template<class F> void rejects(const std::string& reason, F f) {
    try {
        f();
    } catch (const Failure& e) {
        check(std::string(e.what()).find(reason) != std::string::npos);
        return;
    }
    check(false);
}

class MemoryCache final : public Cache {
public:
    Bytes receipt;
    std::array<Bytes, 2> slots;
    unsigned writes{};
    bool fail_save{};
    std::optional<Receipt> load() override {
        return receipt.empty() ? std::nullopt : std::optional<Receipt>(decode(receipt));
    }
    void save(const Receipt& state) override {
        if (fail_save) throw Failure("simulated receipt persistence error");
        receipt = encode(state);
    }
    std::wstring slot(int value) const override { return value == 0 ? L"slot-zero" : L"slot-one"; }
    bool matches(int i, const Bytes& data) override { return slots.at(static_cast<std::size_t>(i)) == data; }
    void stage(int i, const Bytes& data) override { slots.at(static_cast<std::size_t>(i)) = data; ++writes; }
};

class MockDesktop final : public Desktop {
public:
    Snapshot now{true, WallpaperMode::picture, {{selected,{true,old}}, {companion,{true,other}}}};
    enum class Mode { normal, fail_early, fail_late, skip, changed_companion };
    Mode mode{Mode::normal};
    std::vector<std::pair<std::wstring,std::wstring>> calls;
    std::set<std::wstring> missing;
    std::map<std::wstring,std::wstring> aliases;
    unsigned inspected{}, change_on{};
    Snapshot inspect() override {
        if (++inspected == change_on) now.monitors.at(companion).path = L"other changed by user";
        return now;
    }
    bool same_file(const std::wstring& a, const std::wstring& b) override {
        const auto canonical = [&](const std::wstring& value) {
            const auto i = aliases.find(value);
            return i == aliases.end() ? value : i->second;
        };
        return canonical(a) == canonical(b);
    }
    bool readable(const std::wstring& path) override { return !missing.count(path); }
    void set(const std::wstring& id, const std::wstring& path) override {
        calls.emplace_back(id,path);
        if (mode == Mode::fail_early) throw Failure("mock setter error");
        if (mode == Mode::skip) return;
        now.monitors.at(id).path = path;
        if (mode == Mode::fail_late) throw Failure("mock setter cleanup error");
        if (mode == Mode::changed_companion) now.monitors.at(companion).path = L"other unexpectedly changed";
    }
};

void lifecyle() {
    MemoryCache c;
    MockDesktop d;
    check(transact(c,d,selected,&first) == Outcome::applied);
    check(d.calls.size() == 1 && d.calls[0].first == selected && d.calls[0].second == c.slot(0));
    check(d.now.monitors.at(companion).path == other && c.slots[0] == first);
    check(transact(c,d,selected,&first) == Outcome::unchanged);
    check(d.calls.size() == 1 && c.writes == 1);
    check(transact(c,d,selected,&second) == Outcome::applied);
    check(c.slots[0] == first && c.slots[1] == second);
    check(transact(c,d,selected,&third) == Outcome::applied);
    check(c.slots[0] == third && c.slots[1] == second);
    check(transact(c,d,selected,nullptr) == Outcome::restored);
    check(d.now.monitors.at(selected).path == old && d.now.monitors.at(companion).path == other);
    check(c.load()->active == original_slot && c.load()->pending == no_pending);
    check(transact(c,d,selected,nullptr) == Outcome::unchanged);
    check(d.calls.size() == 4 && c.writes == 3);
}

void during_failures() {
    MemoryCache c;
    MockDesktop d;
    transact(c,d,selected,&first);
    d.mode = MockDesktop::Mode::fail_early;
    rejects("mock setter",[&]{ transact(c,d,selected,&second); });
    check(c.load()->pending == 1 && d.now.monitors.at(selected).path == c.slot(0));
    check(c.slots[0] == first && c.slots[1] == second);
    rejects("retry exactly",[&]{ transact(c,d,selected,&third); });
    rejects("retry exactly",[&]{ transact(c,d,selected,nullptr); });
    d.mode = MockDesktop::Mode::normal;
    check(transact(c,d,selected,&second) == Outcome::applied && c.writes == 2);
    d.mode = MockDesktop::Mode::fail_late;
    rejects("mock setter",[&]{ transact(c,d,selected,&third); });
    check(c.load()->pending == 0 && d.now.monitors.at(selected).path == c.slot(0));
    const auto count = d.calls.size();
    d.mode = MockDesktop::Mode::normal;
    check(transact(c,d,selected,&third) == Outcome::unchanged && d.calls.size() == count);
    check(c.load()->active == 0 && c.load()->pending == no_pending);
    d.mode = MockDesktop::Mode::skip;
    rejects("confirm exactly one",[&]{ transact(c,d,selected,nullptr); });
    check(c.load()->pending == original_slot && c.slots[0] == third);
    d.mode = MockDesktop::Mode::normal;
    check(transact(c,d,selected,nullptr) == Outcome::restored);
}

void refusals() {
    MemoryCache c;
    MockDesktop d;
    rejects("no saved original",[&]{ transact(c,d,selected,nullptr); });
    d.now.enabled_local = false;
    rejects("verified static Picture",[&]{ transact(c,d,selected,&first); });
    d.now.enabled_local = true;
    for (const auto mode : { WallpaperMode::spotlight, WallpaperMode::unknown, WallpaperMode::other }) {
        // Spotlight can still report an enabled desktop with populated image paths.
        d.now.wallpaper_mode = mode;
        rejects("verified static Picture",[&]{ transact(c,d,selected,&first); });
        rejects("verified static Picture",[&]{ transact(c,d,selected,nullptr); });
        check(c.receipt.empty() && c.writes == 0 && d.calls.empty());
    }
    d.now.wallpaper_mode = WallpaperMode::picture;
    rejects("not attached",[&]{ transact(c,d,L"misspelled",&first); });
    d.now.monitors.at(selected).attached = false;
    rejects("not attached",[&]{ transact(c,d,selected,&first); });
    d.now.monitors.at(selected).attached = true;
    d.now.monitors.at(companion).path.clear();
    rejects("incomplete",[&]{ transact(c,d,selected,&first); });
    d.now.monitors.at(companion).path = other;
    d.missing.insert(old);
    rejects("no longer readable",[&]{ transact(c,d,selected,&first); });
    d.missing.clear();
    check(c.writes == 0 && d.calls.empty());
    transact(c,d,selected,&first);
    d.now.monitors.at(companion).path = L"alias-to-slot-one";
    d.aliases[L"alias-to-slot-one"] = c.slot(1);
    rejects("no unreferenced",[&]{ transact(c,d,selected,&second); });
    check(c.slots[1].empty() && d.calls.size() == 1);
    rejects("belongs to another monitor",[&]{ transact(c,d,companion,&second); });
    d.now.monitors.at(selected).path = L"manual-change";
    rejects("changed outside",[&]{ transact(c,d,selected,&second); });
    check(c.writes == 1 && d.calls.size() == 1);
}

void races_and_persistence() {
    MemoryCache c;
    MockDesktop d;
    c.fail_save = true;
    rejects("persistence error",[&]{ transact(c,d,selected,&first); });
    check(d.calls.empty() && d.now.monitors.at(selected).path == old);
    c.fail_save = false;
    d.change_on = d.inspected + 2;
    rejects("state changed before publication",[&]{ transact(c,d,selected,&first); });
    check(c.load()->pending == 0 && d.calls.empty());
    rejects("other monitor state changed",[&]{ transact(c,d,selected,&first); });
    check(c.slots[0] == first);
    d.now.monitors.at(companion).path = other;
    transact(c,d,selected,&first);
    d.mode = MockDesktop::Mode::changed_companion;
    rejects("confirm exactly one",[&]{ transact(c,d,selected,&second); });
    check(c.load()->pending == 1 && c.slots[0] == first && c.slots[1] == second);
    rejects("other monitor state changed",[&]{ transact(c,d,selected,&second); });
}

void data_formats() {
    auto state = Receipt{selected, L"old with \u00e9", 0, 1, 0x1020304050607080ULL};
    auto bytes = encode(state);
    check(decode(bytes).id == state.id && decode(bytes).original == state.original &&
          decode(bytes).active == 0 && decode(bytes).pending == 1 &&
          decode(bytes).other_state == state.other_state);
    bytes.back() ^= 32;
    rejects("damaged",[&]{ decode(bytes); });
    const auto add_chunk = [](Bytes& png, std::uint32_t type, const Bytes& body) {
        add32(png, static_cast<std::uint32_t>(body.size()));
        const auto offset = png.size();
        add32(png, type);
        png.insert(png.end(), body.begin(), body.end());
        add32(png, crc(png, offset, png.size()));
    };
    Bytes png{137,80,78,71,13,10,26,10};
    add_chunk(png,0x49484452,{0,0,0,1,0,0,0,1,8,2,0,0,0});
    add_chunk(png,0x49444154,{120,156,99,96,96,96,0,0,0,4,0,1});
    add_chunk(png,0x49454e44,{});
    check(png_envelope(png).width == 1 && png_envelope(png).height == 1);
    auto invalid = png;
    invalid.push_back(0);
    rejects("terminator",[&]{ png_envelope(invalid); });
    invalid = png;
    invalid[25] ^= 1;
    rejects("checksum",[&]{ png_envelope(invalid); });
    invalid = {137,80,78,71,13,10,26,10};
    add_chunk(invalid,0x49484452,{0,1,0,1,0,0,0,1,8,2,0,0,0});
    add_chunk(invalid,0x49444154,{120,156,99,96,96,96,0,0,0,4,0,1});
    add_chunk(invalid,0x49454e44,{});
    rejects("unsupported PNG size",[&]{ png_envelope(invalid); });
}

void cli() {
    auto args = std::vector<std::wstring>{L"--apply",L"--monitor",L"m",L"--cache",L"p",L"--frame",L"x"};
    check(!options(args).commit && options(args).verb == Verb::apply && options(args).monitor == L"m");
    args.push_back(L"--commit");
    check(options(args).commit);
    args.push_back(L"--commit");
    rejects("repeated",[&]{ options(args); });
    rejects("one exact",[]{ options({L"--apply",L"--monitor",L"*",L"--cache",L"p",L"--frame",L"x"}); });
    rejects("unknown",[]{ options({L"--restore",L"--monitor",L"m",L"--cache",L"p",L"--frame",L"x"}); });
    check(!options({L"--restore",L"--monitor",L"m",L"--cache",L"p"}).commit);
    check(options({L"--list-monitors"}).verb == Verb::list);
}
} // namespace

int main(int argc, char* argv[]) {
    lifecyle();
    during_failures();
    refusals();
    races_and_persistence();
    data_formats();
    cli();
    std::cout << "PASS: " << assertions << " offline wallpaper checks\n";
    if (argc == 2) {
        std::ifstream stream(argv[1], std::ios::binary);
        Bytes bytes((std::istreambuf_iterator<char>(stream)), std::istreambuf_iterator<char>());
        const auto dim = png_envelope(bytes);
        std::cout << "PASS: real PNG envelope " << dim.width << "x" << dim.height << '\n';
    }
}
