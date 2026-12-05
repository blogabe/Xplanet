// Read-only feasibility probe. There is deliberately no SetWallpaper here.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <shobjidl.h>

#include <cstdint>
#include <cwchar>
#include <iomanip>
#include <iostream>
#include <memory>
#include <sstream>

namespace {
struct Apartment {
    HRESULT result = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    ~Apartment() { if (SUCCEEDED(result)) CoUninitialize(); }
};
struct Release {
    void operator()(IDesktopWallpaper* value) const { value->Release(); }
};
struct Free {
    void operator()(wchar_t* value) const { CoTaskMemFree(value); }
};

int fail(const char* step, HRESULT result) {
    std::cerr << "xplanet-windows-wallpaper-probe: " << step << " failed (0x"
              << std::hex << static_cast<std::uint32_t>(result) << ")\n";
    return 1;
}

int probe() {
    Apartment apartment;
    if (FAILED(apartment.result)) return fail("COM initialization", apartment.result);
    IDesktopWallpaper* raw = nullptr;
    HRESULT result = CoCreateInstance(CLSID_DesktopWallpaper, nullptr, CLSCTX_ALL,
                                      IID_IDesktopWallpaper, reinterpret_cast<void**>(&raw));
    std::unique_ptr<IDesktopWallpaper, Release> desktop(raw);
    if (FAILED(result) || !desktop) return fail("IDesktopWallpaper", result);
    UINT count = 0;
    result = desktop->GetMonitorDevicePathCount(&count);
    if (FAILED(result)) return fail("enumeration", result);
    if (count > 128) return fail("monitor count limit", E_UNEXPECTED);

    DESKTOP_SLIDESHOW_STATE state{};
    result = desktop->GetStatus(&state);
    if (FAILED(result)) return fail("wallpaper status", result);

    // Buffer the entire report so partial enumeration cannot look like
    // successful JSON. Do not print monitor IDs or image paths.
    std::ostringstream report;
    report << "{\"version\":1,\"wallpaper_state_flags\":" << static_cast<unsigned>(state)
           << ",\"monitors\":[";
    for (UINT i = 0; i < count; ++i) {
        wchar_t* raw_id = nullptr;
        result = desktop->GetMonitorDevicePathAt(i, &raw_id);
        std::unique_ptr<wchar_t, Free> id(raw_id);
        if (FAILED(result) || !id) return fail("monitor ID", result);
        RECT rectangle{};
        result = desktop->GetMonitorRECT(id.get(), &rectangle);
        if (FAILED(result) && result != HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND)) {
            return fail("monitor rectangle", result);
        }
        const std::int64_t width = static_cast<std::int64_t>(rectangle.right) - rectangle.left;
        const std::int64_t height = static_cast<std::int64_t>(rectangle.bottom) - rectangle.top;
        const bool attached = SUCCEEDED(result) && width > 0 && height > 0;
        wchar_t* raw_path = nullptr;
        result = desktop->GetWallpaper(id.get(), &raw_path);
        std::unique_ptr<wchar_t, Free> path(raw_path);
        if (FAILED(result) && attached) return fail("wallpaper readback", result);
        if (i != 0) report << ',';
        report << "{\"index\":" << i << ",\"attached\":" << (attached ? "true" : "false")
               << ",\"width\":" << (attached ? width : 0)
               << ",\"height\":" << (attached ? height : 0)
               << ",\"wallpaper_path_present\":" << (path && *path ? "true" : "false") << '}';
    }
    report << "]}\n";
    std::cout << report.str();
    return std::cout ? 0 : 1;
}
} // namespace

int wmain(int argc, wchar_t* argv[]) {
    if (argc == 2 && std::wcscmp(argv[1], L"--probe") == 0) return probe();
    if (argc == 2 && std::wcscmp(argv[1], L"--help") == 0) {
        std::cout << "Usage: xplanet-windows-wallpaper-probe --probe\n";
        return 0;
    }
    std::cerr << "Pass --probe to query the desktop without changing it.\n";
    return 2;
}
