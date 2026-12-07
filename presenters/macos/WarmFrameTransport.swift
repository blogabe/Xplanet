// GPL-2.0-or-later. See COPYING.
import AppKit
import Darwin
import Foundation

enum WarmPixelFormat: UInt8, Sendable {
    case pngRGB8 = 1
    case rawRGBX8 = 2

    var invocation: String { self == .pngRGB8 ? "--frame-worker" : "--frame-worker-rgbx" }

    func header(_ canvas: Canvas) -> Data {
        var value = Data([88, 80, 87, 49, rawValue, 0, 0, 0])
        for dimension in [canvas.width, canvas.height] {
            withUnsafeBytes(of: UInt32(dimension).bigEndian) { value.append(contentsOf: $0) }
        }
        return value
    }
}

struct WithheldWarmFrame: Error, CustomStringConvertible {
    var description: String { "renderer withheld an incomplete frame" }
}

/// One serial consumer of a fixed-canvas child. A changed canvas or renderer
/// starts a new transport; do not retain unbounded workers across screens.
final class WarmFrameTransport {
    private let cfg: Configuration
    private let canvas: Canvas
    private let format: WarmPixelFormat
    private var child: Process?
    private var input: FileHandle?
    private var output: FileHandle?
    private var reaped: DispatchSemaphore?
    private let limit = 64 * 1024 * 1024

    init(configuration: Configuration, canvas: Canvas, format: WarmPixelFormat = .pngRGB8) {
        cfg = configuration
        self.canvas = canvas
        self.format = format
    }

    deinit { close() }

    func close() {
        // Close stdin first. Renderer exits at its next request boundary.
        try? input?.close()
        try? output?.close()
        input = nil
        output = nil
        if let p = child, let done = reaped {
            if done.wait(timeout: .now() + .milliseconds(100)) == .timedOut {
                if p.isRunning { p.terminate() }
                if done.wait(timeout: .now() + .milliseconds(300)) == .timedOut {
                    if p.isRunning { kill(p.processIdentifier, SIGKILL) }
                    _ = done.wait(timeout: .now() + .seconds(1))
                }
            }
        }
        child = nil
        reaped = nil
    }

    func render(cancellation: Cancellation, recordHash: Bool) throws -> Frame {
        guard !cancellation.isRequested else { throw Failure("warm frame worker cancelled") }
        let deadline = DispatchTime.now() + cfg.timeout
        do {
            if child == nil { try start(deadline: deadline, cancellation: cancellation) }
            guard let input, !cancellation.isRequested else { throw Failure("frame worker cancelled") }
            let fk = input.fileDescriptor
            var request = UInt8(ascii: "F")
            var written: Int
            repeat {
                written = Darwin.write(fk, &request, 1)
            } while written < 0 && errno == EINTR && !cancellation.isRequested && DispatchTime.now() < deadline
            guard written == 1 else { throw Failure("cannot request a warm frame") }

            let header = try exact(4, deadline: deadline, cancellation: cancellation)
            let bytes = header.reduce(0) { (n, byte) in n * 256 + Int(byte) }
            if bytes == 0 { throw WithheldWarmFrame() }
            guard bytes <= limit else { throw Failure("warm frame exceeds byte limit") }
            let data = try exact(bytes, deadline: deadline, cancellation: cancellation)
            if format == .rawRGBX8 {
                return try Frame(rgbx: data, canvas: canvas, recordHash: recordHash)
            }
            return try Frame(data, width: canvas.width, height: canvas.height, recordHash: recordHash)
        } catch let error as WithheldWarmFrame {
            // Content failure, not a framing failure. Retain session and last image.
            throw error
        } catch {
            close()
            throw error
        }
    }

    private func start(deadline: DispatchTime, cancellation: Cancellation) throws {
        let from = Pipe()
        let to = Pipe()
        let input = to.fileHandleForWriting
        let output = from.fileHandleForReading
        guard fcntl(output.fileDescriptor, F_SETFL, O_NONBLOCK) == 0,
              fcntl(input.fileDescriptor, F_SETNOSIGPIPE, 1) == 0 else {
            throw Failure("cannot configure warm frame pipes")
        }
        let p = Process()
        p.executableURL = cfg.renderer
        p.currentDirectoryURL = cfg.scene
        p.arguments = [format.invocation, canvas.argument] + cfg.renderArgs
        p.standardInput = to
        p.standardOutput = from
        let done = DispatchSemaphore(value: 0)
        p.terminationHandler = { _ in done.signal() }
        try p.run()
        child = p
        reaped = done
        self.input = input
        self.output = output
        try to.fileHandleForReading.close()
        try from.fileHandleForWriting.close()
        let hello = try exact(16, deadline: deadline, cancellation: cancellation)
        guard hello == format.header(canvas) else {
            throw Failure("unexpected warm frame worker version, pixel format or canvas")
        }
    }

    private func exact(_ count: Int, deadline: DispatchTime, cancellation: Cancellation) throws -> Data {
        guard let output else { throw Failure("missing warm frame pipe") }
        let fd = output.fileDescriptor
        var result = Data()
        var temp = [UInt8](repeating: 0, count: min(count, 65536))
        while result.count < count {
            let now = DispatchTime.now()
            guard !cancellation.isRequested else { throw Failure("warm frame was cancelled") }
            guard now < deadline else { throw Failure("warm frame timed out") }
            let ms = (deadline.uptimeNanoseconds - now.uptimeNanoseconds) / 1_000_000
            var event = pollfd(fd: fd, events: Int16(POLLIN | POLLHUP), revents: 0)
            let ready = poll(&event, 1, Int32(max(1, min(ms, 100))))
            if ready == 0 || (ready < 0 && errno == EINTR) { continue }
            guard ready > 0 && event.revents & Int16(POLLERR | POLLNVAL) == 0 else {
                throw Failure("warm frame pipe interrupted")
            }
            let remaining = count - result.count
            let n = temp.withUnsafeMutableBytes { Darwin.read(fd, $0.baseAddress, min(remaining, $0.count)) }
            if n < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            guard n > 0 else { throw Failure("warm frame pipe ended before a complete frame") }
            result.append(contentsOf: temp.prefix(n))
        }
        return result
    }
}

/// Owned exclusively by Layer's serial render queue. Cache at most the
/// preferred canvas; different-size secondary displays cannot evict it.
final class DesktopTransport: @unchecked Sendable {
    private let config: Configuration
    private let queue: DispatchQueue
    private var negotiatedFormat: WarmPixelFormat?
    private var warm: WarmFrameTransport?
    private var warmCanvas: Canvas?

    init(_ config: Configuration, queue: DispatchQueue, format: WarmPixelFormat?) {
        self.config = config
        self.queue = queue
        negotiatedFormat = format
    }

    func render(canvas: Canvas, preferred: Canvas?, cancellation: Cancellation, recordHash: Bool) throws -> Frame {
        dispatchPrecondition(condition: .onQueue(queue))
        if let format = negotiatedFormat, preferred == canvas,
           canvas.pixels <= (format == .pngRGB8 ? Canvas.legacyPNGBudgetPixelLimit : 16 * 1024 * 1024) {
            if warmCanvas != canvas {
                warm?.close()
                warm = WarmFrameTransport(configuration: config, canvas: canvas, format: format)
                warmCanvas = canvas
            }
            let started = DispatchTime.now()
            do {
                return try warm!.render(cancellation: cancellation, recordHash: recordHash)
            } catch let error as WithheldWarmFrame {
                throw error
            } catch {
                if cancellation.isRequested {
                    close()
                    throw error
                }
                note("warm worker unavailable; reverting to the one-shot frame pipe")
                close()
                negotiatedFormat = nil
                // Reattempt immediately only if the probe failed quickly,
                // not after expending most of the request timeout.
                let elapsed = Double(DispatchTime.now().uptimeNanoseconds - started.uptimeNanoseconds) / 1e9
                if elapsed > min(config.timeout / 4, 0.5) { throw error }
            }
        }
        return try config.render(canvas: canvas, cancellation: cancellation, recordHash: recordHash)
    }

    func close() {
        dispatchPrecondition(condition: .onQueue(queue))
        warm?.close()
        warm = nil
        warmCanvas = nil
    }
}
