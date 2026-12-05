#pragma once

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <aclapi.h>
#include <sddl.h>

#include "wallpaper_format.hpp"
#include <limits>
#include <memory>

namespace xp::win {
struct Handle {
    HANDLE value{INVALID_HANDLE_VALUE};
    explicit Handle(HANDLE h) : value(h) {}
    Handle() = default;
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
    Handle(Handle&& other) noexcept : value(other.value) { other.value = INVALID_HANDLE_VALUE; }
    Handle& operator=(Handle&& other) noexcept {
        if (this != &other) { close(); value = other.value; other.value = INVALID_HANDLE_VALUE; }
        return *this;
    }
    ~Handle() { close(); }
    explicit operator bool() const { return value != INVALID_HANDLE_VALUE && value != nullptr; }
    void close() { if (*this) CloseHandle(value); value = INVALID_HANDLE_VALUE; }
};
struct Local { void operator()(void* obj) const { LocalFree(obj); } };
inline void require(bool good, const char* message) { if (!good) throw Failure(message); }

inline bool same_text(const std::wstring& a, const std::wstring& b) {
    return CompareStringOrdinal(a.c_str(), -1, b.c_str(), -1, TRUE) == CSTR_EQUAL;
}
inline bool missing(DWORD code) { return code == ERROR_FILE_NOT_FOUND || code == ERROR_PATH_NOT_FOUND; }
inline bool ordinary_path(const std::wstring& path) {
    // Local drive file only; no device namespaces, network shares, or ADS.
    if (!valid_string(path) || path.size() <= 3 ||
        !((path[0] >= L'A' && path[0] <= L'Z') || (path[0] >= L'a' && path[0] <= L'z')) ||
        path[1] != L':' || path[2] != L'\\' || path.back() == L'\\' ||
        path.find_first_of(L":/\"<>|?*", 2) != std::wstring::npos) return false;
    std::array<wchar_t, 32768> normalized{};
    const auto length = GetFullPathNameW(path.c_str(), static_cast<DWORD>(normalized.size()), normalized.data(), nullptr);
    return length && length < normalized.size() && same_text(path, normalized.data()) &&
        GetDriveTypeW(path.substr(0, 3).c_str()) == DRIVE_FIXED;
}
inline BY_HANDLE_FILE_INFORMATION info(const Handle& fd) {
    BY_HANDLE_FILE_INFORMATION value{};
    require(fd && GetFileInformationByHandle(fd.value, &value), "could not inspect a managed file");
    return value;
}
inline std::wstring canonical(const Handle& fd) {
    std::array<wchar_t, 32768> path{};
    auto n = GetFinalPathNameByHandleW(fd.value, path.data(), static_cast<DWORD>(path.size()), FILE_NAME_NORMALIZED);
    require(n && n < path.size(), "unable to resolve a local file path");
    std::wstring str(path.data(), n);
    require(str.rfind(L"\\\\?\\", 0) == 0, "not a normal local Win32 file");
    str.erase(0, 4);
    require(ordinary_path(str), "not a normal local Win32 file");
    return str;
}
inline Handle open_file(const std::wstring& path, bool optional, bool managed = false,
                        DWORD access = GENERIC_READ, DWORD share = FILE_SHARE_READ) {
    require(ordinary_path(path), "files and cache require absolute canonical local-drive paths");
    Handle fd(CreateFileW(path.c_str(), access, share, nullptr, OPEN_EXISTING,
                         FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
    if (!fd && optional && missing(GetLastError())) return fd;
    const auto st = info(fd);
    require(GetFileType(fd.value) == FILE_TYPE_DISK &&
                !(st.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY)) &&
                same_text(path, canonical(fd)) && (!managed || st.nNumberOfLinks == 1),
            "refusing a linked, special, or noncanonical file");
    return fd;
}
inline Bytes read_file(const Handle& fd, std::size_t limit) {
    LARGE_INTEGER length{};
    require(GetFileSizeEx(fd.value, &length) && length.QuadPart >= 0 &&
                static_cast<unsigned long long>(length.QuadPart) <= limit, "file byte limit exceeded");
    Bytes data(static_cast<std::size_t>(length.QuadPart));
    std::size_t got = 0;
    while (got < data.size()) {
        DWORD n = 0;
        require(ReadFile(fd.value, data.data() + got, static_cast<DWORD>(data.size() - got), &n, nullptr) &&
                    n > 0, "incomplete file read");
        got += n;
    }
    return data;
}
inline bool same_file(const std::wstring& a, const std::wstring& b) {
    if (same_text(a, b)) return true;
    const auto fa = open_file(a, true, false, FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE);
    const auto fb = open_file(b, true, false, FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE);
    if (!fa || !fb) return false;
    const auto sa = info(fa), sb = info(fb);
    return sa.dwVolumeSerialNumber == sb.dwVolumeSerialNumber && sa.nFileIndexHigh == sb.nFileIndexHigh &&
        sa.nFileIndexLow == sb.nFileIndexLow;
}
inline Bytes token_value(const Handle& token, TOKEN_INFORMATION_CLASS klass) {
    DWORD needed = 0;
    GetTokenInformation(token.value, klass, nullptr, 0, &needed);
    require(needed > 0, "unable to read the current user token");
    Bytes result(needed);
    require(GetTokenInformation(token.value, klass, result.data(), needed, &needed),
            "unable to read the current user token");
    return result;
}
struct User {
    Handle token;
    Bytes user;
    User() {
        HANDLE h = nullptr;
        require(OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &h), "cannot inspect current user");
        token = Handle(h);
        user = token_value(token, TokenUser);
    }
    PSID sid() { return reinterpret_cast<TOKEN_USER*>(user.data())->User.Sid; }
    bool elevated() {
        auto value = token_value(token, TokenElevation);
        return reinterpret_cast<TOKEN_ELEVATION*>(value.data())->TokenIsElevated != 0;
    }
};

class FileCache final : public Cache {
    std::wstring path_;
    Handle directory_, lock_;
    static inline const Bytes signature{'X','P','W','C','1','\n'};
    std::wstring child(const wchar_t* name) const { return path_ + L"\\" + name; }

    void atomic(const wchar_t* leaf, const wchar_t* temp, const Bytes& data) {
        const auto pending = child(temp), destination = child(leaf);
        {
            Handle fd(CreateFileW(pending.c_str(), GENERIC_WRITE | FILE_READ_ATTRIBUTES, 0, nullptr, OPEN_ALWAYS,
                                  FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
            const auto meta = info(fd);
            require(!(meta.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY)) &&
                        meta.nNumberOfLinks == 1 && same_text(pending, canonical(fd)) &&
                        SetEndOfFile(fd.value), "unsafe staging file");
            DWORD n = 0;
            require(WriteFile(fd.value, data.data(), static_cast<DWORD>(data.size()), &n, nullptr) &&
                        n == data.size() && FlushFileBuffers(fd.value), "could not persist staging file");
        }
        // Check the existing destination before any replacement. The directory
        // is private and the presenter lock excludes other supported writers.
        open_file(destination, true, true, FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_DELETE);
        require(MoveFileExW(pending.c_str(), destination.c_str(),
                            MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH),
                "could not publish stage; prior receipt and wallpaper retained");
    }

    void verify_acl(User& user) {
        PSID owner = nullptr;
        PACL acl = nullptr;
        PSECURITY_DESCRIPTOR raw = nullptr;
        const auto result = GetSecurityInfo(directory_.value, SE_FILE_OBJECT,
            OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION, &owner, nullptr, &acl, nullptr, &raw);
        std::unique_ptr<void, Local> descriptor(raw);
        SECURITY_DESCRIPTOR_CONTROL control{};
        DWORD revision = 0;
        require(result == ERROR_SUCCESS && owner && acl && EqualSid(owner, user.sid()) &&
                    GetSecurityDescriptorControl(raw, &control, &revision) &&
                    (control & SE_DACL_PROTECTED), "cache must have a private non-inheriting owner ACL");
        std::array<BYTE, SECURITY_MAX_SID_SIZE> sys{}, admins{};
        DWORD as = static_cast<DWORD>(admins.size()), ss = static_cast<DWORD>(sys.size());
        require(CreateWellKnownSid(WinLocalSystemSid, nullptr, sys.data(), &ss) &&
                    CreateWellKnownSid(WinBuiltinAdministratorsSid, nullptr, admins.data(), &as),
                "could not validate cache ACL trustees");
        for (DWORD i = 0; i < acl->AceCount; ++i) {
            void* raw_ace = nullptr;
            require(GetAce(acl, i, &raw_ace), "invalid cache ACL");
            const auto* head = static_cast<const ACE_HEADER*>(raw_ace);
            require(head->AceType == ACCESS_ALLOWED_ACE_TYPE, "unexpected cache ACL entry");
            auto* ace = static_cast<ACCESS_ALLOWED_ACE*>(raw_ace);
            PSID sid = &ace->SidStart;
            require(EqualSid(sid, user.sid()) || EqualSid(sid, sys.data()) || EqualSid(sid, admins.data()),
                    "cache ACL permits another account");
        }
    }

public:
    FileCache(std::wstring path, User& user, bool may_create) : path_(std::move(path)) {
        require(ordinary_path(path_), "cache must be an absolute canonical local-drive path");
        const auto parent = path_.substr(0, path_.find_last_of(L'\\'));
        require(ordinary_path(parent), "cache must be inside an ordinary local directory");
        Handle parent_fd(CreateFileW(parent.c_str(), FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                    nullptr, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS |
                                    FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
        const auto parent_info = info(parent_fd);
        require((parent_info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) &&
                    !(parent_info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
                    same_text(parent, canonical(parent_fd)), "cache parent is not canonical");
        bool created = false;
        if (may_create) {
            LPWSTR raw_sid = nullptr;
            require(ConvertSidToStringSidW(user.sid(), &raw_sid), "could not identify cache owner");
            std::unique_ptr<void, Local> sid(raw_sid);
            const std::wstring acl = std::wstring(L"D:P(A;OICI;FA;;;") + raw_sid + L")(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)";
            PSECURITY_DESCRIPTOR raw_sd = nullptr;
            require(ConvertStringSecurityDescriptorToSecurityDescriptorW(acl.c_str(), SDDL_REVISION_1,
                        &raw_sd, nullptr), "could not construct a private cache ACL");
            std::unique_ptr<void, Local> sd(raw_sd);
            SECURITY_ATTRIBUTES attrs{sizeof(SECURITY_ATTRIBUTES), raw_sd, FALSE};
            created = CreateDirectoryW(path_.c_str(), &attrs) != 0;
            if (!created) require(GetLastError() == ERROR_ALREADY_EXISTS, "could not create private cache");
        }
        directory_ = Handle(CreateFileW(path_.c_str(), READ_CONTROL | FILE_READ_ATTRIBUTES,
                                      FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
                                      FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
        const auto st = info(directory_);
        require((st.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) &&
                    !(st.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
                    same_text(canonical(directory_), path_), "cache is not a canonical directory");
        verify_acl(user);
        if (!created) {
            const auto marker = open_file(child(L"owner"), true, true);
            require(marker && read_file(marker, signature.size()) == signature,
                    "not an owned Windows presenter cache");
        }
        lock_ = Handle(CreateFileW(child(L"lock").c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr,
                                   OPEN_ALWAYS, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
        const auto lock_info = info(lock_);
        require(!(lock_info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY)) &&
                    lock_info.nNumberOfLinks == 1 && same_text(canonical(lock_), child(L"lock")),
                "unsafe presenter lock");
        if (created) atomic(L"owner", L"receipt.tmp", signature);
    }
    std::wstring slot(int i) const override {
        require(i == 0 || i == 1, "invalid managed slot");
        return child(i == 0 ? L"frame-0.png" : L"frame-1.png");
    }
    std::optional<Receipt> load() override {
        const auto fd = open_file(child(L"receipt"), true, true);
        if (!fd) return std::nullopt;
        return decode(read_file(fd, 64U * 1024U));
    }
    void save(const Receipt& receipt) override { atomic(L"receipt", L"receipt.tmp", encode(receipt)); }
    bool matches(int i, const Bytes& data) override {
        const auto fd = open_file(slot(i), true, true);
        return fd && read_file(fd, max_frame_bytes) == data;
    }
    void stage(int i, const Bytes& data) override {
        require(i == 0 || i == 1, "invalid managed slot");
        atomic(i == 0 ? L"frame-0.png" : L"frame-1.png", L"frame.tmp", data);
    }
};
} // namespace xp::win
