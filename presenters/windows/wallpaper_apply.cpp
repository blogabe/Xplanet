// Explicit staged file-backed adapter. Dry runs never activate desktop COM.
#include "wallpaper_cli.hpp"
#include "wallpaper_win_store.hpp"
#include <shobjidl.h>
#include <wincodec.h>

#include <iostream>
#include <memory>
#include <sstream>

namespace {
using namespace xp;
using xp::win::require;

template<class T> struct Release {
    void operator()(T* ptr) const { ptr->Release(); }
};
template<class T> using Com = std::unique_ptr<T, Release<T>>;
struct Free { void operator()(wchar_t* ptr) const { CoTaskMemFree(ptr); } };

void checked(HRESULT code, const char* detail) {
    if (SUCCEEDED(code)) return;
    std::ostringstream error;
    error << detail << " (0x" << std::hex << static_cast<std::uint32_t>(code) << ')';
    throw Failure(error.str());
}
struct Apartment {
    Apartment() { checked(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED), "COM initialization failed"); }
    ~Apartment() { CoUninitialize(); }
};

void decode_frame(Bytes& bytes, Dimensions dims) {
    IWICImagingFactory* raw_factory = nullptr;
    checked(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER,
                             IID_IWICImagingFactory, reinterpret_cast<void**>(&raw_factory)),
            "Windows imaging component is unavailable");
    Com<IWICImagingFactory> factory(raw_factory);
    IWICStream* raw_stream = nullptr;
    checked(factory->CreateStream(&raw_stream), "could not create a PNG input stream");
    Com<IWICStream> stream(raw_stream);
    checked(stream->InitializeFromMemory(bytes.data(), static_cast<DWORD>(bytes.size())), "unreadable PNG input");
    IWICBitmapDecoder* raw_decoder = nullptr;
    checked(factory->CreateDecoderFromStream(stream.get(), nullptr, WICDecodeMetadataCacheOnLoad, &raw_decoder),
            "could not decode PNG");
    Com<IWICBitmapDecoder> decoder(raw_decoder);
    GUID format{};
    UINT count = 0;
    checked(decoder->GetContainerFormat(&format), "unrecognized PNG type");
    checked(decoder->GetFrameCount(&count), "could not count PNG frames");
    require(IsEqualGUID(format, GUID_ContainerFormatPng) && count == 1, "one ordinary PNG frame is required");
    IWICBitmapFrameDecode* raw_frame = nullptr;
    checked(decoder->GetFrame(0, &raw_frame), "could not open PNG pixels");
    Com<IWICBitmapFrameDecode> frame(raw_frame);
    UINT width = 0, height = 0;
    checked(frame->GetSize(&width, &height), "could not read PNG dimensions");
    require(width == dims.width && height == dims.height, "PNG header and decoded size disagree");
    IWICFormatConverter* raw_convert = nullptr;
    checked(factory->CreateFormatConverter(&raw_convert), "could not create PNG conversion");
    Com<IWICFormatConverter> convert(raw_convert);
    checked(convert->Initialize(frame.get(), GUID_WICPixelFormat32bppBGRA, WICBitmapDitherTypeNone,
                                nullptr, 0.0, WICBitmapPaletteTypeCustom), "unreadable PNG pixel format");
    const auto stride = width * 4U;
    Bytes raster(stride * height);
    checked(convert->CopyPixels(nullptr, stride, static_cast<UINT>(raster.size()), raster.data()),
            "incomplete or invalid PNG pixels");
}

void session(xp::win::User& user) {
    DWORD id = 0;
    require(!user.elevated() && !GetSystemMetrics(SM_REMOTESESSION) && GetShellWindow() &&
                ProcessIdToSessionId(GetCurrentProcessId(), &id) &&
                id == WTSGetActiveConsoleSessionId(),
            "requires the non-elevated local interactive Windows desktop");
}

class NativeDesktop final : public Desktop {
    Com<IDesktopWallpaper> iface_;
    bool enabled_local() {
        DESKTOP_SLIDESHOW_STATE flags{};
        checked(iface_->GetStatus(&flags), "cannot query wallpaper status");
        // This describes enable/slideshow state, not Picture versus Spotlight.
        return flags == DSS_ENABLED && !GetSystemMetrics(SM_REMOTESESSION);
    }
    static WallpaperMode wallpaper_mode() {
        // COM returned DSS_ENABLED and a readable path on a confirmed Spotlight
        // desktop. The documented settings reader returned no data there.
        // Do not enable native writes until a positive Picture check is qualified.
        return WallpaperMode::unknown;
    }
public:
    NativeDesktop() {
        IDesktopWallpaper* raw = nullptr;
        checked(CoCreateInstance(CLSID_DesktopWallpaper, nullptr, CLSCTX_ALL, IID_IDesktopWallpaper,
                                reinterpret_cast<void**>(&raw)), "IDesktopWallpaper unavailable");
        iface_.reset(raw);
    }
    Snapshot inspect() override {
        Snapshot result;
        result.enabled_local = enabled_local();
        result.wallpaper_mode = wallpaper_mode();
        UINT count = 0;
        checked(iface_->GetMonitorDevicePathCount(&count), "cannot enumerate monitors");
        require(count <= 128, "monitor count limit exceeded");
        for (UINT i = 0; i < count; ++i) {
            LPWSTR raw_id = nullptr;
            checked(iface_->GetMonitorDevicePathAt(i, &raw_id), "cannot read exact monitor ID");
            std::unique_ptr<wchar_t, Free> id(raw_id);
            require(id && *id, "empty monitor identifier");
            RECT rect{};
            const auto attached = iface_->GetMonitorRECT(id.get(), &rect);
            if (attached != HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND)) {
                checked(attached, "cannot distinguish an attached monitor");
            }
            LPWSTR raw_path = nullptr;
            checked(iface_->GetWallpaper(id.get(), &raw_path), "cannot verify every wallpaper reference");
            std::unique_ptr<wchar_t, Free> path(raw_path);
            require(path && *path && readable(path.get()), "unreadable wallpaper reference; no update");
            const bool shown = attached == S_OK && rect.right > rect.left && rect.bottom > rect.top;
            const auto result_insert = result.monitors.emplace(id.get(), Monitor{shown, path.get()});
            require(result_insert.second, "duplicate monitor identity");
        }
        return result;
    }
    bool same_file(const std::wstring& a, const std::wstring& b) override { return win::same_file(a, b); }
    bool readable(const std::wstring& file) override {
        if (!win::ordinary_path(file)) return false;
        const auto handle = win::open_file(file, true, false, GENERIC_READ,
                                          FILE_SHARE_READ | FILE_SHARE_WRITE);
        LARGE_INTEGER size{};
        return handle && GetFileSizeEx(handle.value, &size) && size.QuadPart > 0;
    }
    void set(const std::wstring& id, const std::wstring& path) override {
        require(!id.empty() && win::ordinary_path(path), "explicit monitor and canonical file required");
        require_static_picture(enabled_local(), wallpaper_mode());
        checked(iface_->SetWallpaper(id.c_str(), path.c_str()), "Windows did not accept the wallpaper");
    }
};

void usage() {
    std::cout << "xplanet-windows-wallpaper-apply --list-monitors\n"
        "xplanet-windows-wallpaper-apply --apply --monitor DEVICE --cache C:\\private\\cache"
        " --frame C:\\path\\frame.png [--commit]\n"
        "xplanet-windows-wallpaper-apply --restore --monitor DEVICE --cache C:\\private\\cache [--commit]\n"
        "Without --commit, apply and restore are local dry runs; no COM desktop access.\n";
}

int execute(const Options& opts) {
    if (opts.verb == Verb::help) { usage(); return 0; }
    if (opts.verb == Verb::list) {
        win::User user;
        session(user);
        Apartment apartment;
        NativeDesktop desktop;
        for (const auto& monitor : desktop.inspect().monitors) {
            if (monitor.second.attached) std::wcout << monitor.first << L'\n';
        }
        return std::wcout ? 0 : 1;
    }
    require(win::ordinary_path(opts.cache), "cache needs an absolute canonical local-drive path");
    const bool applying = opts.verb == Verb::apply;
    Bytes bytes;
    Dimensions dims{};
    if (applying) {
        bytes = win::read_file(win::open_file(opts.frame, false), max_frame_bytes);
        dims = png_envelope(bytes);
    }
    if (!opts.commit) {
        std::cout << "Dry run: " << (applying ? "frame envelope validated" : "restore options validated")
                  << "; no cache or desktop changed. Live monitor and decode checks occur only on commit.\n";
        return 0;
    }
    win::User user;
    session(user);
    Apartment apartment;
    NativeDesktop desktop;
    target(desktop.inspect(), opts.monitor);
    if (applying) decode_frame(bytes, dims);
    win::FileCache cache(opts.cache, user, applying);
    const auto result = transact(cache, desktop, opts.monitor, applying ? &bytes : nullptr);
    std::cout << (result == Outcome::unchanged ? "No desktop change needed."
                : result == Outcome::restored ? "Original wallpaper path restored."
                : "Wallpaper confirmed for one selected monitor.") << '\n';
    return 0;
}
} // namespace

int wmain(int argc, wchar_t* argv[]) {
    try {
        return execute(options(std::vector<std::wstring>(argv + 1, argv + argc)));
    } catch (const std::exception& err) {
        std::cerr << "xplanet-windows-wallpaper-apply: " << err.what() << '\n';
        return 1;
    }
}
