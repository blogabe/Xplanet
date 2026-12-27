// Derived from Xplanet's GPL-2.0-or-later desktop helper.
import AppKit
import Darwin
import ImageIO
import CryptoKit
import zlib

func note(_ s: String) {
    try? FileHandle.standardError.write(contentsOf: Data(("xplanet-desktop: " + s + "\n").utf8))
}

// Legacy offsets are in backing pixels, relative to the top-left
// unless negative, in which case the axis is anchored to the far edge.
// Preserve the sign of -0, which aligns to the right or bottom exactly.
struct Placement: Sendable {
    let source: Canvas
    private let x: Int
    private let y: Int
    private let right: Bool
    private let bottom: Bool

    init(_ setting: String) throws {
        let signs = setting.indices.filter { setting[$0] == "+" || setting[$0] == "-" }
        func axis(_ value: Substring) -> Int? {
            guard (1...5).contains(value.utf8.count),
                  value.utf8.allSatisfy({ (48...57).contains($0) }),
                  let number = Int(value), number <= 32768 else { return nil }
            return number
        }
        guard signs.count == 2,
              let x = axis(setting[setting.index(after: signs[0])..<signs[1]]),
              let y = axis(setting[setting.index(after: signs[1])...]) else {
            throw Failure("invalid desktop placement; expected WIDTHxHEIGHT+X+Y")
        }
        source = try Canvas(argument: String(setting[..<signs[0]]))
        self.x = x
        self.y = y
        right = setting[signs[0]] == "-"
        bottom = setting[signs[1]] == "-"
    }

    func compose(_ image: CGImage, on canvas: Canvas) throws -> CGImage {
        guard image.width == source.width, image.height == source.height,
              let context = CGContext(data: nil, width: canvas.width, height: canvas.height,
                                      bitsPerComponent: 8, bytesPerRow: 0,
                                      space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else {
            throw Failure("cannot compose desktop placement at the requested dimensions")
        }
        let left = right ? canvas.width - source.width - x : x
        let top = bottom ? canvas.height - source.height - y : y
        context.setFillColor(gray: 0, alpha: 1)
        context.fill(CGRect(x: 0, y: 0, width: canvas.width, height: canvas.height))
        context.interpolationQuality = .none
        context.setBlendMode(.copy)
        context.draw(image, in: CGRect(x: left, y: canvas.height - source.height - top,
                                       width: source.width, height: source.height))
        guard let result = context.makeImage() else { throw Failure("cannot publish placed desktop image") }
        return result
    }
}

struct Frame: @unchecked Sendable {
    let image: CGImage
    var hash: String?
    private init(image: CGImage, hash: String?) {
        self.image = image
        self.hash = hash
    }
    func positioned(_ placement: Placement, on canvas: Canvas) throws -> Frame {
        Frame(image: try placement.compose(image, on: canvas), hash: hash)
    }
    func writePNG(to url: URL) throws {
        guard let target = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil)
        else { throw Failure("cannot open placement proof PNG") }
        CGImageDestinationAddImage(target, image, nil)
        guard CGImageDestinationFinalize(target) else { throw Failure("cannot write placement proof PNG") }
    }
    private static func validPNG(_ data: Data) -> Bool {
        let signature: [UInt8] = [137,80,78,71,13,10,26,10]
        guard data.starts(with: signature), data.count >= 33 else { return false }
        return data.withUnsafeBytes { raw in
            let bytes = raw.bindMemory(to: UInt8.self)
            guard let base = bytes.baseAddress else { return false }
            func u32(_ i: Int) -> UInt32 {
                UInt32(bytes[i]) << 24 | UInt32(bytes[i+1]) << 16
                    | UInt32(bytes[i+2]) << 8 | UInt32(bytes[i+3])
            }
            var offset = 8
            var imageData = false
            while offset <= bytes.count - 12 {
                let length = Int(u32(offset))
                guard length <= bytes.count - offset - 12 else { return false }
                let type = u32(offset + 4)
                if offset == 8 && (type != 0x49484452 || length != 13) { return false } // IHDR
                let crc = crc32(0, base.advanced(by: offset + 4), UInt32(length + 4))
                guard crc == u32(offset + 8 + length) else { return false }
                if type == 0x49444154 { imageData = true } // IDAT
                offset += length + 12
                if type == 0x49454e44 { // IEND
                    return imageData && length == 0 && offset == bytes.count
                }
            }
            return false
        }
    }
    init(_ data: Data, width: Int, height: Int, recordHash: Bool) throws {
        guard Self.validPNG(data),
              let source = CGImageSourceCreateWithData(data as CFData, nil),
              CGImageSourceGetStatus(source) == .statusComplete,
              let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let w = props[kCGImagePropertyPixelWidth] as? Int, let h = props[kCGImagePropertyPixelHeight] as? Int,
              w == width, h == height,
              let img = CGImageSourceCreateImageAtIndex(source, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary),
              CGImageSourceGetStatusAtIndex(source, 0) == .statusComplete else {
            throw Failure("incomplete or invalid PNG")
        }
        image = img
        if recordHash { hash = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() }
    }
    init(rgbx: Data, canvas: Canvas, recordHash: Bool) throws {
        let rowBytes = canvas.width * 4
        let space = CGColorSpaceCreateDeviceRGB()
        let layout = CGBitmapInfo(rawValue: CGImageAlphaInfo.noneSkipLast.rawValue)
        guard rgbx.count == rowBytes * canvas.height,
              let provider = CGDataProvider(data: rgbx as CFData),
              let raw = CGImage(width: canvas.width, height: canvas.height, bitsPerComponent: 8,
                                bitsPerPixel: 32, bytesPerRow: rowBytes, space: space,
                                bitmapInfo: layout, provider: provider, decode: nil,
                                shouldInterpolate: false, intent: .defaultIntent) else {
            throw Failure("warm raw frame has invalid dimensions or length")
        }
        image = raw
        if recordHash { hash = SHA256.hash(data: rgbx).map { String(format: "%02x", $0) }.joined() }
    }
}

final class Cancellation: @unchecked Sendable {
    private let lock = NSLock()
    private var requested = false
    var isRequested: Bool {
        lock.lock()
        defer { lock.unlock() }
        return requested
    }
    func request() {
        lock.lock()
        requested = true
        lock.unlock()
    }
}

/// Identity is anchored to this launch, not refreshed from a new selection.
private struct ReviewedScene: Sendable {
    let root: String
    let scene: String
    let paths: [String]
    let identities: [FileIdentity]
    let protocolArgument: String

    init(root: String, renderer: String, scene: String) throws {
        guard root.hasPrefix("/"), scene.hasPrefix(root + "/"), scene.hasSuffix(".toml") else {
            throw Failure("invalid reviewed desktop scene path")
        }
        paths = [root + "/config/desktop-v2.scene", scene, renderer]
        identities = paths.compactMap { FileIdentity.read($0, noFollow: true) }
        guard identities.count == paths.count else {
            throw Failure("reviewed desktop scene, selection or renderer is missing")
        }
        // The schema only selects a native protocol. Its verifier still
        // owns receipt trust; do not infer a downgrade on verification errors.
        guard identities[0].size > 0 && identities[0].size <= 16 * 1024 else {
            throw Failure("invalid reviewed desktop selection receipt length")
        }
        let fd = open(paths[0], O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        guard fd >= 0 else { throw Failure("reviewed desktop selection could not be opened") }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        guard let raw = try handle.read(upToCount: 16 * 1024 + 1),
              raw.count == Int(identities[0].size),
              FileIdentity.read(paths[0], noFollow: true) == identities[0],
              let object = try JSONSerialization.jsonObject(with: raw) as? [String: Any],
              let schema = object["schema"] as? Int,
              [2, 3, 4].contains(schema) else {
            throw Failure("invalid reviewed desktop selection receipt")
        }
        protocolArgument = schema == 4 ? "--toml-handoff-v2" : "--toml-handoff-v1"
        self.root = root
        self.scene = scene
    }

    func requireUnchanged() throws {
        let current = paths.compactMap { FileIdentity.read($0, noFollow: true) }
        guard current == identities else {
            throw Failure("reviewed desktop scene changed; review it again and restart")
        }
    }
}

struct Configuration: Sendable {
    static let usage = """
    Usage: xplanet-desktop /renderer /scene-directory cadence timeout attempt-count -- [renderer options]
      cadence and timeout are in seconds; attempt-count 0 runs until stopped.
      Normally started by the Xplanet launcher. No system wallpaper is set.
    """
    let renderer: URL
    let scene: URL
    let renderArgs: [String]
    let cadence: TimeInterval
    let timeout: TimeInterval
    let attempts: Int
    let placement: Placement?
    let centerFitAspect: Canvas?
    private let reviewed: ReviewedScene?

    init(_ args: [String]) throws {
        guard args.count >= 6, args[5] == "--", args[0].hasPrefix("/"), args[1].hasPrefix("/"),
              let cadence = Double(args[2]), cadence.isFinite, cadence >= 0.5, cadence <= 86400,
              let timeout = Double(args[3]), timeout.isFinite, timeout >= 0.1, timeout <= 3600,
              let attempts = Int(args[4]), attempts >= 0 else {
            throw Failure(Self.usage)
        }
        var directory: ObjCBool = false
        guard FileManager.default.isExecutableFile(atPath: args[0]),
              FileManager.default.fileExists(atPath: args[1], isDirectory: &directory), directory.boolValue else {
            throw Failure("renderer must be executable and scene directory must exist")
        }
        renderer = URL(fileURLWithPath: args[0])
        scene = URL(fileURLWithPath: args[1], isDirectory: true)
        renderArgs = Array(args.dropFirst(6))
        self.cadence = cadence
        self.timeout = timeout
        self.attempts = attempts
        let environment = ProcessInfo.processInfo.environment
        placement = try environment["XPLANET_V2_PLACEMENT"].map(Placement.init)
        centerFitAspect = try environment["XPLANET_V2_CENTER_FIT"].map { try Canvas(argument: $0) }
        if let root = environment["XPLANET_V2_REVIEW_ROOT"] {
            guard let position = renderArgs.firstIndex(of: "--scene"), position + 1 < renderArgs.count else {
                throw Failure("a reviewed desktop requires an authored scene")
            }
            reviewed = try ReviewedScene(root: root, renderer: renderer.path, scene: renderArgs[position + 1])
        } else {
            reviewed = nil
        }
        if centerFitAspect != nil && (placement != nil || !renderArgs.contains("--scene")) {
            throw Failure("centered fit requires an authored scene without explicit placement")
        }
    }

    func renderFitted(_ fit: CenteredFit, on canvas: Canvas, cancellation: Cancellation, recordHash: Bool) throws -> Frame {
        let frame = try render(canvas: fit.source, cancellation: cancellation, recordHash: recordHash,
                               labelScaleMilli: fit.labelScaleMilli)
        return try frame.positioned(Placement(fit.placementArgument), on: canvas)
    }

    func render(canvas: Canvas, cancellation: Cancellation, recordHash: Bool,
                labelScaleMilli: Int? = nil) throws -> Frame {
        var args = ["--frame-pipe", canvas.argument] + renderArgs
        if let labelScaleMilli { args += ["--display-label-scale", String(labelScaleMilli)] }
        let bytes = try rendererOutput(args, byteLimit: canvas.oneShotPNGByteLimit, cancellation: cancellation)
        return try Frame(bytes, width: canvas.width, height: canvas.height, recordHash: recordHash)
    }

    func verifyReview(cancellation: Cancellation) throws {
        guard let reviewed else { return }
        try reviewed.requireUnchanged()
        let output: Data
        do {
            output = try rendererOutput([reviewed.protocolArgument, "verify", reviewed.root],
                                        byteLimit: 8192, cancellation: cancellation)
        } catch {
            throw Failure("reviewed desktop selection did not verify; review it again and restart")
        }
        guard output == Data((reviewed.scene + "\n").utf8) else {
            throw Failure("reviewed desktop selection changed; review it again and restart")
        }
        try reviewed.requireUnchanged()
    }

    func checkReviewUnchanged() throws { try reviewed?.requireUnchanged() }

    private func rendererOutput(_ args: [String], byteLimit: Int, cancellation: Cancellation) throws -> Data {
        if cancellation.isRequested { throw Failure("interrupted") }
        let p = Process()
        let pipe = Pipe()
        let input = pipe.fileHandleForReading
        let fd = input.fileDescriptor
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { throw Failure("cannot configure frame pipe") }
        p.executableURL = renderer
        p.currentDirectoryURL = scene
        p.arguments = args
        p.standardOutput = pipe
        let done = DispatchSemaphore(value: 0)
        p.terminationHandler = { _ in done.signal() }
        try p.run()
        try? pipe.fileHandleForWriting.close()
        var reaped = false
        defer {
            try? input.close()
            if !reaped {
                if p.isRunning { p.terminate() }
                if done.wait(timeout: .now() + .seconds(1)) == .timedOut {
                    if p.isRunning { kill(p.processIdentifier, SIGKILL) }
                    done.wait()
                }
            }
        }
        let deadline = DispatchTime.now() + timeout
        var result = Data()
        var buffer = [UInt8](repeating: 0, count: 64 * 1024)
        while true {
            if cancellation.isRequested { throw Failure("interrupted") }
            let now = DispatchTime.now()
            guard now < deadline else { throw Failure("renderer timed out") }
            let remaining = (deadline.uptimeNanoseconds - now.uptimeNanoseconds) / 1_000_000
            var event = pollfd(fd: fd, events: Int16(POLLIN | POLLHUP), revents: 0)
            let available = poll(&event, 1, Int32(max(1, min(remaining, 250))))
            if available == 0 || (available < 0 && errno == EINTR) { continue }
            guard available > 0, event.revents & Int16(POLLERR | POLLNVAL) == 0 else {
                throw Failure("frame pipe interrupted")
            }
            let count = buffer.withUnsafeMutableBytes { Darwin.read(fd, $0.baseAddress, $0.count) }
            if count == 0 { break }
            if count < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            guard count > 0 else { throw Failure("cannot read frame pipe") }
            guard result.count <= byteLimit - count else { throw Failure("frame pipe exceeded byte limit") }
            result.append(contentsOf: buffer.prefix(count))
        }
        while true {
            if cancellation.isRequested { throw Failure("interrupted") }
            let now = DispatchTime.now()
            guard now < deadline else { throw Failure("renderer timed out") }
            if done.wait(timeout: min(deadline, now + .milliseconds(250))) == .success {
                reaped = true
                break
            }
        }
        guard p.terminationReason == .exit, p.terminationStatus == 0 else {
            throw Failure("renderer terminated (\(p.terminationStatus))")
        }
        guard !result.isEmpty else { throw Failure("no fresh frame") }
        return result
    }
}
