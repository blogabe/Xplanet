#pragma once

#include "wallpaper_transaction.hpp"
#include <array>

namespace xp {
inline std::uint32_t u32(const Bytes& bytes, std::size_t pos) {
    if (pos > bytes.size() || bytes.size() - pos < 4) throw Failure("truncated input");
    return static_cast<std::uint32_t>(bytes[pos]) << 24 |
        static_cast<std::uint32_t>(bytes[pos + 1]) << 16 |
        static_cast<std::uint32_t>(bytes[pos + 2]) << 8 | bytes[pos + 3];
}
inline void add32(Bytes& bytes, std::uint32_t value) {
    for (int shift = 24; shift >= 0; shift -= 8) bytes.push_back(static_cast<unsigned char>(value >> shift));
}
inline constexpr auto crc_table() {
    std::array<std::uint32_t, 256> values{};
    for (std::uint32_t index = 0; index < values.size(); ++index) {
        auto v = index;
        for (unsigned j = 0; j < 8; ++j) v = (v >> 1) ^ ((v & 1U) ? 0xedb88320U : 0U);
        values[index] = v;
    }
    return values;
}
inline std::uint32_t crc(const Bytes& bytes, std::size_t start, std::size_t end) {
    constexpr auto table = crc_table();
    std::uint32_t value = 0xffffffffU;
    for (auto i = start; i < end; ++i) value = table[(value ^ bytes[i]) & 255] ^ (value >> 8);
    return value ^ 0xffffffffU;
}

struct Dimensions { std::uint32_t width{}, height{}; };

inline Dimensions png_envelope(const Bytes& bytes) {
    constexpr std::array<unsigned char, 8> magic{{137,80,78,71,13,10,26,10}};
    if (bytes.size() < 45 || bytes.size() > max_frame_bytes ||
        !std::equal(magic.begin(), magic.end(), bytes.begin())) {
        throw Failure("expected a complete bounded PNG");
    }
    Dimensions dims{};
    bool data = false;
    unsigned metadata = 0;
    std::size_t pos = 8;
    for (unsigned chunks = 0; chunks < 100000 && bytes.size() - pos >= 12; ++chunks) {
        const auto length = u32(bytes, pos);
        if (length > bytes.size() - pos - 12) throw Failure("truncated PNG chunk");
        const auto end = pos + length + 12;
        const auto type = u32(bytes, pos + 4);
        if (crc(bytes, pos + 4, end - 4) != u32(bytes, end - 4)) {
            throw Failure("PNG checksum mismatch");
        }
        if (!chunks) {
            if (type != 0x49484452 || length != 13) throw Failure("missing PNG header");
            dims = {u32(bytes, pos + 8), u32(bytes, pos + 12)};
            if (!dims.width || !dims.height || dims.width > 32768 || dims.height > 32768 ||
                static_cast<std::uint64_t>(dims.width) * dims.height > 24000000 ||
                bytes[pos + 16] != 8 || (bytes[pos + 17] != 2 && bytes[pos + 17] != 6) ||
                bytes[pos + 18] != 0 || bytes[pos + 19] != 0 || bytes[pos + 20] != 0) {
                throw Failure("unsupported PNG size or format");
            }
        } else if (type == 0x49444154) {
            if (length) data = true;
        } else if (type == 0x49454e44) {
            if (data && !length && end == bytes.size()) return dims;
            throw Failure("invalid PNG terminator");
        } else {
            unsigned bit = 0;
            switch (type) {
            case 0x73524742: if (length == 1) bit = 1; break; // sRGB
            case 0x67414d41: if (length == 4) bit = 2; break; // gAMA
            case 0x6348524d: if (length == 32) bit = 4; break; // cHRM
            case 0x70485973: if (length == 9) bit = 8; break; // pHYs
            }
            if (!bit || data || (metadata & bit)) throw Failure("unexpected PNG frame chunk");
            metadata |= bit;
        }
        pos = end;
    }
    throw Failure("missing PNG terminator");
}

inline bool valid_string(const std::wstring& str) {
    return !str.empty() && str.size() <= 4096 && std::all_of(str.begin(), str.end(), [](wchar_t c) {
        return c >= 32 && c != 127;
    });
}

inline Bytes encode(const Receipt& s) {
    if (!valid_string(s.id) || !valid_string(s.original) || !valid_slot(s.active) ||
        (s.pending != no_pending && !valid_slot(s.pending)) || s.active == s.pending) {
        throw Failure("unsafe wallpaper receipt");
    }
    Bytes out{'X','P','W','1'};
    add32(out, static_cast<std::uint32_t>(s.active + 2));
    add32(out, static_cast<std::uint32_t>(s.pending + 2));
    add32(out, static_cast<std::uint32_t>(s.other_state >> 32));
    add32(out, static_cast<std::uint32_t>(s.other_state));
    for (const auto* str : { &s.id, &s.original }) {
        add32(out, static_cast<std::uint32_t>(str->size()));
        for (auto c : *str) add32(out, static_cast<std::uint32_t>(c));
    }
    add32(out, crc(out, 0, out.size()));
    return out;
}

inline Receipt decode(const Bytes& bytes) {
    if (bytes.size() < 32 || u32(bytes, 0) != 0x58505731 ||
        crc(bytes, 0, bytes.size() - 4) != u32(bytes, bytes.size() - 4)) {
        throw Failure("damaged or unsupported wallpaper receipt");
    }
    const auto active = u32(bytes, 4), pending = u32(bytes, 8);
    if (active < 1 || active > 3 || pending > 3 || active == pending) {
        throw Failure("invalid wallpaper receipt slot");
    }
    Receipt s;
    s.active = static_cast<int>(active) - 2;
    s.pending = static_cast<int>(pending) - 2;
    s.other_state = (static_cast<std::uint64_t>(u32(bytes, 12)) << 32) | u32(bytes, 16);
    std::size_t i = 20;
    for (auto* str : { &s.id, &s.original }) {
        auto length = u32(bytes, i);
        i += 4;
        if (!length || length > 4096 || i > bytes.size() - 4 ||
            length > (bytes.size() - 4 - i) / 4) throw Failure("invalid wallpaper receipt text");
        for (unsigned k = 0; k < length; ++k, i += 4) {
            const auto c = u32(bytes, i);
            if (c < 32 || c == 127 || c > 0xffff) throw Failure("invalid wallpaper receipt character");
            str->push_back(static_cast<wchar_t>(c));
        }
    }
    if (i != bytes.size() - 4) throw Failure("extra wallpaper receipt data");
    return s;
}
} // namespace xp
