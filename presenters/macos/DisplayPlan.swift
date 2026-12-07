// Derived from Xplanet's GPL-2.0-or-later desktop helper.
import Foundation
import Darwin

struct Failure: Error, CustomStringConvertible {
    let description: String
    init(_ description: String) { self.description = description }
}

struct Canvas: Hashable, Sendable {
    let width: Int
    let height: Int
    var argument: String { "\(width)x\(height)" }
    var pixels: Int { width * height }
    static let nativeRenderPixelLimit = 7680 * 4320
    static let legacyPNGBudgetPixelLimit = 24_000_000
    var oneShotPNGByteLimit: Int {
        // Keep the old bound for existing canvas sizes. UHD RGB needs up to
        // about 95 MiB uncompressed, plus PNG framing and compression overhead.
        (pixels > Self.legacyPNGBudgetPixelLimit ? 128 : 64) * 1024 * 1024
    }

    // Oversized backing is allowed only when composing a separately
    // bounded render onto it. A 36 MP composition cap admits 8K while
    // the display plan still caps retained distinct canvases at 48 MP.
    init(width: Int, height: Int, forComposition: Bool = false) throws {
        let pixelLimit = forComposition ? 36_000_000 : Self.nativeRenderPixelLimit
        guard width > 0, height > 0, width <= 32768, height <= 32768,
              width <= pixelLimit / height else { throw Failure("unsupported display pixel dimensions") }
        self.width = width
        self.height = height
    }

    // Keep full-screen presentation when a scaled HiDPI backing is over the
    // render cap. Render at the logical size the legacy presenter used; keep
    // the display window full size. Explicit placement still uses backing pixels.
    static func desktop(backingWidth: Int, backingHeight: Int,
                        logicalWidth: Int, logicalHeight: Int,
                        placed: Bool, nativeUHD: Bool = false) throws -> Canvas {
        if let native = try? Canvas(width: backingWidth, height: backingHeight,
                                    forComposition: placed),
           placed || nativeUHD || native.pixels <= legacyPNGBudgetPixelLimit {
            return native
        }
        guard !placed, backingWidth > 0, backingHeight > 0,
              backingWidth <= 32768, backingHeight <= 32768,
              logicalWidth > 0, logicalHeight > 0,
              logicalWidth <= backingWidth, logicalHeight <= backingHeight
        else { throw Failure("unsupported display pixel dimensions") }
        let fallback = try Canvas(width: logicalWidth, height: logicalHeight)
        guard nativeUHD || fallback.pixels <= legacyPNGBudgetPixelLimit else {
            throw Failure("unsupported display pixel dimensions")
        }
        return fallback
    }

    init(argument: String, forComposition: Bool = false) throws {
        let pieces = argument.split(separator: "x", omittingEmptySubsequences: false)
        guard pieces.count == 2, let width = Int(pieces[0]), let height = Int(pieces[1]) else {
            throw Failure("expected a WIDTHxHEIGHT canvas")
        }
        try self.init(width: width, height: height, forComposition: forComposition)
    }
}

/// Fitted source dimensions and label scale are resolved per display.
struct CenteredFit: Hashable, Sendable {
    let source: Canvas
    let x: Int
    let y: Int
    let labelScaleMilli: Int

    init(aspect: Canvas, canvas: Canvas, logicalWidth: Int, logicalHeight: Int) throws {
        guard logicalWidth > 0, logicalHeight > 0 else {
            throw Failure("centered fit requires valid display points")
        }
        let width: Int
        let height: Int
        if canvas.width * aspect.height >= canvas.height * aspect.width {
            height = canvas.height
            width = max(1, height * aspect.width / aspect.height)
        } else {
            width = canvas.width
            height = max(1, width * aspect.height / aspect.width)
        }
        source = try Canvas(width: width, height: height)
        x = (canvas.width - width) / 2
        y = (canvas.height - height) / 2
        // The fitted surface occupies the same fraction of the output raster
        // and the display's logical rectangle, so those fractions cancel.
        let scale = min(Double(canvas.width) / Double(logicalWidth),
                        Double(canvas.height) / Double(logicalHeight))
        labelScaleMilli = Int((scale * 1000).rounded())
        guard (125...8000).contains(labelScaleMilli) else {
            throw Failure("unsupported display label scale")
        }
    }

    var placementArgument: String { "\(source.argument)+\(x)+\(y)" }
}

struct DisplayFrameKey: Hashable, Sendable {
    let canvas: Canvas
    let fit: CenteredFit?
}

struct DisplayTarget: Equatable {
    // Stable physical/logical display UUID, not a changing screen array index.
    let id: String
    let key: DisplayFrameKey
    var canvas: Canvas { key.canvas }

    init(id: String, canvas: Canvas, fit: CenteredFit? = nil) {
        self.id = id
        key = DisplayFrameKey(canvas: canvas, fit: fit)
    }
}

struct DisplayPlan {
    enum SleepSource: Hashable { case system, screens }

    struct Render: Equatable, Sendable {
        let serial: UInt64
        let epoch: UInt64
        let key: DisplayFrameKey
        let ids: [String]
        var canvas: Canvas { key.canvas }
    }

    private struct Group {
        let key: DisplayFrameKey
        var ids: [String]
    }

    private(set) var targets: [DisplayTarget] = []
    private(set) var active: Render?
    private(set) var passes = 0
    private var queue: [Group] = []
    private var epoch: UInt64 = 0
    private var serial: UInt64 = 0
    private var dirty = false
    private var sleepSources = Set<SleepSource>()
    var isAwake: Bool { sleepSources.isEmpty }

    // At most eight windows and 48M pixels of distinct last-good frames.
    // Identical output geometry and annotation scale share one decoded frame.
    // For a mode change, transient old and replacement frames can coexist.
    static let displayLimit = 8
    static let pixelLimit = 48_000_000

    @discardableResult
    mutating func reconcile(_ inventory: [DisplayTarget]) -> Bool {
        var ids = Set<String>()
        var canvases = Set<DisplayFrameKey>()
        var pixels = 0
        var proposed: [DisplayTarget] = []
        for target in inventory {
            if proposed.count == Self.displayLimit { break }
            guard ids.insert(target.id).inserted else { continue }
            if !canvases.contains(target.key) {
                guard target.canvas.pixels <= Self.pixelLimit - pixels else { continue }
                canvases.insert(target.key)
                pixels += target.canvas.pixels
            }
            proposed.append(target)
        }
        guard proposed != targets else { return false }
        targets = proposed
        invalidate()
        return true
    }

    // Invalidate as soon as AppKit reports a geometry change; a delayed
    // notification handler will then recapture the final screen inventory.
    mutating func invalidate() {
        epoch &+= 1
        queue = []
        dirty = true
    }

    @discardableResult
    mutating func sleep(_ source: SleepSource) -> Bool {
        guard sleepSources.insert(source).inserted else { return false }
        invalidate()
        return true
    }

    @discardableResult
    mutating func wake(_ source: SleepSource) -> Bool {
        // A wake may be received without the matching sleep (e.g. launched
        // overnight); re-resolve once when both suspension reasons are clear.
        sleepSources.remove(source)
        guard isAwake else { return false }
        invalidate()
        return true
    }

    mutating func requestRefresh() { dirty = true }

    mutating func next(attemptLimit: Int = 0) -> Render? {
        guard isAwake, active == nil, !targets.isEmpty else { return nil }
        if queue.isEmpty {
            guard dirty, attemptLimit == 0 || passes < attemptLimit else { return nil }
            dirty = false
            passes += 1
            for target in targets {
                if let i = queue.firstIndex(where: { $0.key == target.key }) {
                    queue[i].ids.append(target.id)
                } else {
                    queue.append(Group(key: target.key, ids: [target.id]))
                }
            }
        }
        let group = queue.removeFirst()
        serial &+= 1
        let ticket = Render(serial: serial, epoch: epoch, key: group.key, ids: group.ids)
        active = ticket
        return ticket
    }

    // A cancelled renderer or a resize may race with completion. An older
    // ticket cannot publish over the last-good image or clear newer work.
    mutating func complete(_ ticket: Render) -> Bool {
        guard active == ticket else { return false }
        active = nil
        return isAwake && ticket.epoch == epoch
    }
}

/// A new layer may publish only a complete, current display batch.
/// Retain one frame per policy-budgeted distinct key. Never combine passes,
/// even if the surviving keys after a failed render happen to match.
struct FirstDisplayBatch<Value> {
    private var epoch: UInt64?
    private var pass: Int?
    private var failed = false
    private var frames: [DisplayFrameKey: Value] = [:]

    mutating func invalidate() {
        epoch = nil
        pass = nil
        failed = false
        frames.removeAll()
    }

    private mutating func begin(_ ticket: DisplayPlan.Render, pass: Int) {
        if epoch != ticket.epoch || self.pass != pass {
            invalidate()
            epoch = ticket.epoch
            self.pass = pass
        }
    }

    mutating func reject(_ ticket: DisplayPlan.Render, pass: Int) {
        begin(ticket, pass: pass)
        failed = true
        frames.removeAll()
    }

    mutating func stage(_ frame: Value, _ ticket: DisplayPlan.Render, pass: Int,
                        expected: Set<DisplayFrameKey>) -> [DisplayFrameKey: Value]? {
        begin(ticket, pass: pass)
        guard !failed, expected.contains(ticket.key) else { return nil }
        frames[ticket.key] = frame
        guard frames.count == expected.count, Set(frames.keys) == expected else { return nil }
        let batch = frames
        invalidate()
        return batch
    }
}

func desktopStatusURL(_ path: String?) -> URL? {
    guard let path, path.hasPrefix("/"), path.utf8.count < 4096 else { return nil }
    let url = URL(fileURLWithPath: path)
    guard ["local.xplanet.desktop.status.plist", "local.xplanet.desktop.alt.status.plist"]
        .contains(url.lastPathComponent) else { return nil }
    let directory = url.deletingLastPathComponent()
    let capacity = confstr(_CS_DARWIN_USER_TEMP_DIR, nil, 0)
    guard capacity > 1, capacity < 4096 else { return nil }
    var configuredPath = [CChar](repeating: 0, count: capacity)
    guard confstr(_CS_DARWIN_USER_TEMP_DIR, &configuredPath, capacity) == capacity else { return nil }
    let bytes = configuredPath.dropLast().map { UInt8(bitPattern: $0) }
    guard let configured = String(bytes: bytes, encoding: .utf8),
          let canonical = realpath(configured, nil) else { return nil }
    defer { free(canonical) }
    // Foundation may preserve /var even after resolving symlinks.
    // The launcher sends the POSIX-canonical directory (/private/var).
    guard String(cString: canonical) == directory.path else { return nil }
    var details = stat()
    guard lstat(directory.path, &details) == 0, details.st_uid == geteuid(),
          details.st_mode & (S_IFMT | 0o777) == (S_IFDIR | 0o700) else { return nil }
    return url
}
