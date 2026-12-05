// Derived from Xplanet's GPL-2.0-or-later desktop helper.
import AppKit
import Darwin
import ImageIO
import CryptoKit
import zlib

func note(_ s: String) {
    try? FileHandle.standardError.write(contentsOf: Data(("xplanet-desktop: " + s + "\n").utf8))
}

struct Frame: @unchecked Sendable {
    let image: CGImage
    var hash: String?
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
    }
    func render(canvas: Canvas, cancellation: Cancellation, recordHash: Bool) throws -> Frame {
        if cancellation.isRequested { throw Failure("interrupted") }
        let p = Process()
        let pipe = Pipe()
        let input = pipe.fileHandleForReading
        let fd = input.fileDescriptor
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { throw Failure("cannot configure frame pipe") }
        p.executableURL = renderer
        p.currentDirectoryURL = scene
        p.arguments = ["--frame-pipe", canvas.argument] + renderArgs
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
            guard result.count <= 64 * 1024 * 1024 - count else { throw Failure("frame pipe exceeded byte limit") }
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
        return try Frame(result, width: canvas.width, height: canvas.height, recordHash: recordHash)
    }
}
