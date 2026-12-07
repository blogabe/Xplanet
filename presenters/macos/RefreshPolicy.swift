// GPL-2.0-or-later. See COPYING.
import Darwin
import Foundation

/// Used as an invalidation hint, not as proof that two textures have the same
/// bytes. The warm cache verifies actual source bytes independently.
struct FileIdentity: Equatable, Sendable {
    let device: dev_t
    let inode: ino_t
    let size: off_t
    let mtimeSeconds: Int
    let mtimeNanos: Int
    let ctimeSeconds: Int
    let ctimeNanos: Int

    static func read(_ path: String, noFollow: Bool = false) -> Self? {
        var value = stat()
        let status = path.withCString { fstatat(AT_FDCWD, $0, &value, noFollow ? AT_SYMLINK_NOFOLLOW : 0) }
        guard status == 0 && (value.st_mode & S_IFMT) == S_IFREG else { return nil }
        return Self(device: value.st_dev, inode: value.st_ino, size: value.st_size,
                    mtimeSeconds: value.st_mtimespec.tv_sec, mtimeNanos: value.st_mtimespec.tv_nsec,
                    ctimeSeconds: value.st_ctimespec.tv_sec, ctimeNanos: value.st_ctimespec.tv_nsec)
    }
}

/// Caller supplies monotonic time and, when available, an estimate from the
/// resolved scene. Unknown geometry preserves the configured timer.
struct RefreshPolicy {
    let nominal: TimeInterval
    let floor: TimeInterval
    let retryDelay: TimeInterval
    private var lastSuccess: TimeInterval?
    private var retryAfter = -Double.infinity
    private var acceptedAssets: [String: FileIdentity] = [:]
    private var dirty = true

    init(nominal: TimeInterval, floor: TimeInterval, retryDelay: TimeInterval) {
        precondition(nominal.isFinite && floor.isFinite && retryDelay.isFinite)
        precondition(nominal > 0 && floor > 0 && retryDelay > 0)
        self.nominal = nominal
        self.floor = min(nominal, floor)
        self.retryDelay = retryDelay
    }

    mutating func invalidate() { dirty = true }

    func due(at now: TimeInterval, awake: Bool, rendering: Bool,
             motionPixelsPerSecond: Double?, assets: [String: FileIdentity]) -> Bool {
        guard awake && !rendering && now >= retryAfter else { return false }
        guard let lastSuccess else { return true }
        let elapsed = now - lastSuccess
        if elapsed >= nominal { return true }  // Fallback also checks changes a stat cannot see.
        guard elapsed >= floor else { return false }
        if dirty || assets != acceptedAssets { return true }
        guard let v = motionPixelsPerSecond, v.isFinite, v > 0 else { return false }
        return v * elapsed >= 1
    }

    /// Only acknowledge the identities captured for the frame that actually
    /// displayed. The presenter must independently reject a stale topology.
    mutating func displayed(at now: TimeInterval, assets: [String: FileIdentity]) {
        lastSuccess = now
        acceptedAssets = assets
        dirty = false
        retryAfter = -Double.infinity
    }

    mutating func failed(at now: TimeInterval) {
        dirty = true
        retryAfter = now + retryDelay
    }
}

/// Opt-in only. The caller owns the list of resolved scene assets to watch.
/// A timestamp is never accepted as data provenance or a cache proof.
struct RefreshWatch {
    let paths: [String]
    private let root: String

    init?(setting: String?, scene: URL) {
        guard let setting, !setting.isEmpty else { return nil }
        let listed = setting.split(separator: "\n", omittingEmptySubsequences: false)
        guard listed.count <= 64,
              listed.allSatisfy({ !($0.utf8.contains(0)) && $0.utf8.count <= 1024
                  && $0.split(separator: "/", omittingEmptySubsequences: false)
                      .allSatisfy({ !$0.isEmpty && $0 != "." && $0 != ".." }) }) else { return nil }
        root = scene.resolvingSymlinksInPath().standardizedFileURL.path
        paths = Array(Set(listed.map { scene.appendingPathComponent(String($0)).path })).sorted()
    }

    func snapshot() -> [String: FileIdentity] {
        Dictionary(uniqueKeysWithValues: paths.compactMap { path in
            let resolved = URL(fileURLWithPath: path).resolvingSymlinksInPath().standardizedFileURL.path
            guard resolved.hasPrefix(root + "/") else { return nil }
            return FileIdentity.read(resolved).map { (path, $0) }
        })
    }
}

/// Narrow trial: apparent solar drift for a live fixed-camera rectangular
/// Earth scene. An estimate, not a guarantee about individual pixel deltas.
enum RectangularEarthMotion {
    static func supports(_ arguments: [String]) -> Bool {
        func values(_ key: String) -> [String] {
            arguments.enumerated().compactMap { i, argument in
                if argument == key, i + 1 < arguments.count { return arguments[i + 1] }
                if argument.hasPrefix(key + "=") { return String(argument.dropFirst(key.count + 1)) }
                return nil
            }
        }
        let known = Set(["-projection", "-target", "-latitude", "-longitude", "-searchdir",
                         "-config", "-starfreq", "-background", "-marker_file", "-arc_file"])
        let flags = arguments.filter { $0.hasPrefix("-") && Double($0) == nil }
        guard flags.allSatisfy({ known.contains(String($0.split(separator: "=", maxSplits: 1)[0])) }),
              values("-projection") == ["rectangular"], values("-target") == ["earth"],
              values("-latitude").count == 1, values("-longitude").count == 1,
              let lat = Double(values("-latitude")[0]), lat.isFinite, abs(lat) <= 90,
              let lon = Double(values("-longitude")[0]), lon.isFinite else { return false }
        return true
    }

    static func pixelsPerSecond(canvas: Canvas) -> Double {
        Double(canvas.width) / 86400
    }
}
