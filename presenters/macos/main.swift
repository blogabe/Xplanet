// Derived from Xplanet's GPL-2.0-or-later desktop helper.
import AppKit
import ColorSync
import Darwin

@MainActor
final class Layer: NSObject, NSApplicationDelegate {
    private struct Screen {
        let id: String
        let screen: NSScreen
        let target: DisplayTarget
        var canvas: Canvas { target.canvas }
    }

    @MainActor
    private final class Surface {
        let view = NSImageView()
        let window: NSWindow

        @MainActor
        init(_ screen: NSScreen) {
            window = NSWindow(contentRect: screen.frame, styleMask: .borderless,
                              backing: .buffered, defer: false)
            window.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.desktopWindow)) + 1)
            window.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle]
            window.ignoresMouseEvents = true
            window.isExcludedFromWindowsMenu = true
            window.isReleasedWhenClosed = false
            view.imageScaling = .scaleAxesIndependently
            window.contentView = view
        }
    }

    private enum Event: Sendable {
        case topology, systemSleep, systemWake, screensSleep, screensWake
    }

    private let configuration: Configuration
    private let worker: DispatchQueue
    private let transport: DesktopTransport
    private let watch: RefreshWatch?
    private let tracksMotion: Bool
    private var refreshPolicy: RefreshPolicy?
    private var plan = DisplayPlan()
    private var timer: Timer?
    private var rebuild: Task<Void, Never>?
    private var finishTimer: Task<Void, Never>?
    private var screens: [String: Screen] = [:]
    private var surfaces: [String: Surface] = [:]
    private var renderCancellation: Cancellation?
    private var observers: [(NotificationCenter, NSObjectProtocol)] = []
    private var signals: [DispatchSourceSignal] = []
    private var successfulFrames = 0
    private var failures: [DisplayFrameKey: String] = [:]
    private var lastInventoryWarnings: [String] = []
    private var finished = false

    init(_ configuration: Configuration) {
        self.configuration = configuration
        let queue = DispatchQueue(label: "org.xplanet.desktop.render", qos: .utility)
        worker = queue
        let setting = ProcessInfo.processInfo.environment["XPLANET_V2_WARM"]
        let format: WarmPixelFormat? = setting == "1" ? .pngRGB8 : (setting == "raw" ? .rawRGBX8 : nil)
        transport = DesktopTransport(configuration, queue: queue, format: format)
        watch = RefreshWatch(setting: ProcessInfo.processInfo.environment["XPLANET_V2_REFRESH_WATCH"],
                             scene: configuration.scene)
        tracksMotion = ProcessInfo.processInfo.environment["XPLANET_V2_REFRESH_MOTION"] == "1"
            && RectangularEarthMotion.supports(configuration.renderArgs)
        if watch != nil || tracksMotion {
            refreshPolicy = RefreshPolicy(nominal: configuration.cadence, floor: 30, retryDelay: 30)
        }
    }

    var exitStatus: Int32 {
        configuration.attempts > 0 && successfulFrames == 0 ? 1 : 0
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard !NSScreen.screens.isEmpty else { note("no screen in GUI session"); exit(1) }
        for sig in [SIGTERM, SIGINT, SIGHUP] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler { [weak self] in self?.stop() }
            source.resume()
            signals.append(source)
        }
        observe(NotificationCenter.default, NSApplication.didChangeScreenParametersNotification, .topology)
        let workspace = NSWorkspace.shared.notificationCenter
        observe(workspace, NSWorkspace.willSleepNotification, .systemSleep)
        observe(workspace, NSWorkspace.didWakeNotification, .systemWake)
        observe(workspace, NSWorkspace.screensDidSleepNotification, .screensSleep)
        observe(workspace, NSWorkspace.screensDidWakeNotification, .screensWake)
        let interval = refreshPolicy == nil ? configuration.cadence : min(configuration.cadence, 10)
        let refreshTimer = Timer(timeInterval: interval, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.timerTick() }
        }
        RunLoop.main.add(refreshTimer, forMode: .common)
        timer = refreshTimer
        refresh()
    }

    private func observe(_ center: NotificationCenter, _ name: Notification.Name, _ event: Event) {
        let observer = center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.handle(event) }
        }
        observers.append((center, observer))
    }

    private func handle(_ event: Event) {
        guard !finished else { return }
        switch event {
        case .systemSleep:
            if plan.sleep(.system) { cancelAndSuspend() }
        case .screensSleep:
            if plan.sleep(.screens) { cancelAndSuspend() }
        case .systemWake:
            if plan.wake(.system) { settleScreens() }
        case .screensWake:
            if plan.wake(.screens) { settleScreens() }
        case .topology:
            plan.invalidate()
            settleScreens()
        }
    }

    private func cancelAndSuspend() {
        rebuild?.cancel()
        rebuild = nil
        renderCancellation?.request()
    }

    private func settleScreens() {
        cancelAndSuspend()
        guard plan.isAwake else { return }
        // A mode/mirroring change may send several notifications as AppKit
        // updates its inventory. Do not publish a frame for any interim plan.
        rebuild = Task { @MainActor [weak self] in
            do { try await Task.sleep(for: .milliseconds(150)) }
            catch { return }
            guard let self, !self.finished else { return }
            self.rebuild = nil
            self.refresh()
        }
    }

    private func currentScreens() -> ([Screen], [String]) {
        let screens = NSScreen.screens.compactMap { screen -> (CGDirectDisplayID, NSScreen)? in
            let key = NSDeviceDescriptionKey("NSScreenNumber")
            guard let number = screen.deviceDescription[key] as? NSNumber else { return nil }
            return (number.uint32Value, screen)
        }
        let displayIDs = Set(screens.map(\.0))
        let primary = CGMainDisplayID()
        // Main first under the budget. Keep the same priority for other
        // displays regardless of the user's menu-bar selection or arrangement.
        var working: [(Bool, Screen)] = []
        var warnings: [String] = []
        var ids = Set<String>()
        for (displayID, screen) in screens {
            let mirrorSource = CGDisplayMirrorsDisplay(displayID)
            if mirrorSource != kCGNullDirectDisplay && displayIDs.contains(mirrorSource) { continue }
            guard let uuid = CGDisplayCreateUUIDFromDisplayID(displayID)?.takeRetainedValue(),
                  let uuidString = CFUUIDCreateString(nil, uuid) else {
                warnings.append("skipping a display without a stable identity")
                continue
            }
            let id = uuidString as String
            guard ids.insert(id).inserted else {
                warnings.append("skipping a duplicate display identity")
                continue
            }
            // This is AppKit's drawable size. It is not the logical screen
            // frame in points, nor always the panel's native scan-out size
            // when macOS scales/interpolates a mode.
            let backing = screen.convertRectToBacking(screen.frame)
            let width = backing.width.rounded()
            let height = backing.height.rounded()
            let logicalWidth = screen.frame.width.rounded()
            let logicalHeight = screen.frame.height.rounded()
            guard (1...32768).contains(width), (1...32768).contains(height),
                  (1...32768).contains(logicalWidth), (1...32768).contains(logicalHeight),
                  let canvas = try? Canvas.desktop(backingWidth: Int(width), backingHeight: Int(height),
                                                   logicalWidth: Int(logicalWidth), logicalHeight: Int(logicalHeight),
                                                   placed: configuration.placement != nil,
                                                   nativeUHD: configuration.centerFitAspect != nil) else {
                warnings.append("skipping a display with unsupported backing size \(width)×\(height)")
                continue
            }
            if canvas.width != Int(width) || canvas.height != Int(height) {
                warnings.append("backing size \(Int(width))×\(Int(height)) exceeds the render budget; filling display with \(canvas.argument)")
            }
            let fit: CenteredFit?
            if let aspect = configuration.centerFitAspect {
                do {
                    fit = try CenteredFit(aspect: aspect, canvas: canvas,
                                          logicalWidth: Int(logicalWidth), logicalHeight: Int(logicalHeight))
                } catch {
                    warnings.append("skipping centered fit for a display: \(error)")
                    continue
                }
            } else {
                fit = nil
            }
            let target = DisplayTarget(id: id, canvas: canvas, fit: fit)
            working.append((displayID == primary, Screen(id: id, screen: screen, target: target)))
        }
        let ordered = working.sorted {
            if $0.0 != $1.0 { return $0.0 }
            return $0.1.id < $1.1.id
        }.map(\.1)
        return (ordered, warnings)
    }

    private func reconcileScreens() {
        let (inventory, warnings) = currentScreens()
        if plan.reconcile(inventory.map(\.target)) {
            renderCancellation?.request()
            let remaining = Set(plan.targets.map(\.key))
            failures = failures.filter { remaining.contains($0.key) }
        }
        let included = Set(plan.targets.map(\.id))
        screens = Dictionary(uniqueKeysWithValues: inventory.filter { included.contains($0.id) }.map { ($0.id, $0) })
        for id in Array(surfaces.keys) {
            guard let surface = surfaces[id] else { continue }
            if let current = screens[id] {
                // Keep this display's final good image until a replacement
                // for its new dimensions is available; never re-use one from
                // another display as an interim result.
                if surface.window.frame != current.screen.frame {
                    surface.window.setFrame(current.screen.frame, display: true)
                }
            } else {
                surface.window.orderOut(nil)
                surface.window.close()
                surfaces.removeValue(forKey: id)
            }
        }
        var messages = warnings
        let skipped = inventory.count - screens.count
        if skipped > 0 { messages.append("display budget omitted \(skipped) screen(s)") }
        messages.sort()
        if messages != lastInventoryWarnings {
            for message in messages { note(message) }
            lastInventoryWarnings = messages
        }
    }

    private func timerTick() {
        guard let policy = refreshPolicy else {
            refresh()
            return
        }
        guard !finished, plan.isAwake, rebuild == nil, plan.active == nil else { return }
        let speed = tracksMotion ? plan.targets.first.map { RectangularEarthMotion.pixelsPerSecond(canvas: configuration.placement?.source ?? $0.key.fit?.source ?? $0.canvas) } : nil
        guard policy.due(at: ProcessInfo.processInfo.systemUptime, awake: true, rendering: false,
                         motionPixelsPerSecond: speed, assets: watch?.snapshot() ?? [:]) else { return }
        refresh()
    }

    private func refresh() {
        guard !finished, plan.isAwake, rebuild == nil else { return }
        reconcileScreens()
        plan.requestRefresh()
        launchNext()
    }

    private func launchNext() {
        guard !finished, rebuild == nil, plan.isAwake else { return }
        guard let ticket = plan.next(attemptLimit: configuration.attempts) else {
            if plan.active == nil && configuration.attempts > 0 &&
                (plan.passes >= configuration.attempts || screens.isEmpty) {
                scheduleFinish()
            }
            return
        }
        let cancellation = Cancellation()
        renderCancellation = cancellation
        let preferred = plan.targets.first?.key
        let transport = self.transport
        let placement = configuration.placement
        let recordHash = configuration.attempts > 0
        let assetSnapshot: [String: FileIdentity]? = ticket.key == preferred && refreshPolicy != nil
            ? (watch?.snapshot() ?? [:]) : nil
        let configuration = self.configuration
        worker.async {
            let result = Result {
                if let fit = ticket.key.fit {
                    return try configuration.renderFitted(fit, on: ticket.canvas,
                                                          cancellation: cancellation, recordHash: recordHash)
                }
                let frame = try transport.render(canvas: placement?.source ?? ticket.canvas,
                                                 preferred: placement?.source ?? preferred?.canvas,
                                                 cancellation: cancellation, recordHash: recordHash)
                if let placement { return try frame.positioned(placement, on: ticket.canvas) }
                return frame
            }
            DispatchQueue.main.async { self.renderComplete(ticket, result, assetSnapshot: assetSnapshot) }
        }
    }

    private func renderComplete(_ ticket: DisplayPlan.Render, _ result: Result<Frame, Error>,
                                assetSnapshot: [String: FileIdentity]?) {
        if finished { return }
        // Check the effective backing size again before publication, even
        // if a screen notification has not yet been delivered.
        if plan.isAwake && rebuild == nil { reconcileScreens() }
        let canPresent = plan.complete(ticket)
        renderCancellation = nil
        if canPresent {
            switch result {
            case .success(let frame):
                failures.removeValue(forKey: ticket.key)
                let image = NSImage(cgImage: frame.image, size: .zero)
                for id in ticket.ids {
                    guard let current = screens[id], current.target.key == ticket.key else { continue }
                    let surface = surfaces[id] ?? Surface(current.screen)
                    surfaces[id] = surface
                    surface.view.image = image
                    if surface.window.frame != current.screen.frame {
                        surface.window.setFrame(current.screen.frame, display: true)
                    }
                    surface.window.orderBack(nil)
                    if configuration.attempts > 0 {
                        let backing = surface.view.convertToBacking(surface.view.bounds)
                        let renderCanvas = configuration.placement?.source ?? ticket.key.fit?.source ?? ticket.canvas
                        note("view backing \(backing.width)×\(backing.height); renderer \(renderCanvas.argument)")
                    }
                    successfulFrames += 1
                }
                if let assetSnapshot {
                    refreshPolicy?.displayed(at: ProcessInfo.processInfo.systemUptime, assets: assetSnapshot)
                }
                if let hash = frame.hash {
                    note("presented \(plan.passes) \(hash)")
                }
            case .failure(let error):
                let failure = String(describing: error)
                if failures[ticket.key] != failure || configuration.attempts > 0 {
                    note("rejected \(plan.passes): \(failure) [\(ticket.canvas.argument)]")
                }
                failures[ticket.key] = failure
                if assetSnapshot != nil { refreshPolicy?.failed(at: ProcessInfo.processInfo.systemUptime) }
            }
        }
        launchNext()
    }

    private func scheduleFinish() {
        guard finishTimer == nil else { return }
        // Preserve the existing bounded trial's pause for inspecting the
        // final image; production attempts=0 does not use this timer.
        finishTimer = Task { @MainActor [weak self] in
            do { try await Task.sleep(for: .milliseconds(500)) }
            catch { return }
            self?.stop()
        }
    }

    private func stop() {
        guard !finished else { return }
        finished = true
        timer?.invalidate()
        finishTimer?.cancel()
        for (center, observer) in observers { center.removeObserver(observer) }
        observers.removeAll()
        for signalSource in signals { signalSource.cancel() }
        cancelAndSuspend()
        for surface in surfaces.values { surface.window.orderOut(nil) }
        let transport = self.transport
        worker.async {
            transport.close()
            DispatchQueue.main.async {
                NSApp.stop(nil)
                self.wakeApp()
            }
        }
    }

    // Wake NSApplication.run after stopping even if the user is idle.
    private func wakeApp() {
        if let event = NSEvent.otherEvent(with: .applicationDefined, location: .zero,
                                          modifierFlags: [], timestamp: 0, windowNumber: 0,
                                          context: nil, subtype: 0, data1: 0, data2: 0) {
            NSApp.postEvent(event, atStart: true)
        }
    }
}

do {
    var arguments = Array(CommandLine.arguments.dropFirst())
    if arguments == ["--help"] {
        print(Configuration.usage)
    } else if arguments == ["--capabilities"] {
        // Package handshake only. Do not open AppKit or start a renderer.
        print("Warm frame transport: 1")
        print("Asset refresh watch: 1")
        print("Desktop placement: 1")
        print("Desktop centered fit: 1")
    } else if arguments.first == "--check-centered-fit" {
        guard arguments.count > 4 else { throw Failure(Configuration.usage) }
        let canvas = try Canvas(argument: arguments[1])
        let logical = try Canvas(argument: arguments[2])
        let output = arguments[3]
        arguments.removeFirst(4)
        let config = try Configuration(arguments)
        guard let aspect = config.centerFitAspect else { throw Failure("desktop centered fit is not set") }
        let fit = try CenteredFit(aspect: aspect, canvas: canvas, logicalWidth: logical.width, logicalHeight: logical.height)
        try config.renderFitted(fit, on: canvas, cancellation: Cancellation(), recordHash: false)
            .writePNG(to: URL(fileURLWithPath: output))
        print("\(fit.placementArgument) labels \(fit.labelScaleMilli)")
    } else if arguments.first == "--check-placement" {
        guard arguments.count > 4 else { throw Failure(Configuration.usage) }
        let mode = arguments[1]
        let canvas = try Canvas(argument: arguments[2], forComposition: true)
        let output = arguments[3]
        arguments.removeFirst(4)
        let config = try Configuration(arguments)
        guard let placement = config.placement else { throw Failure("desktop placement is not set") }
        let cancel = Cancellation()
        if mode == "one-shot" {
            let frame = try config.render(canvas: placement.source, cancellation: cancel, recordHash: false)
            try frame.positioned(placement, on: canvas).writePNG(to: URL(fileURLWithPath: output))
        } else {
            guard mode == "warm-png" || mode == "warm-rgbx" else { throw Failure("unknown transport") }
            let transport = WarmFrameTransport(configuration: config, canvas: placement.source,
                                               format: mode == "warm-png" ? .pngRGB8 : .rawRGBX8)
            defer { transport.close() }
            for index in 1...2 {
                let frame = try transport.render(cancellation: cancel, recordHash: false)
                try frame.positioned(placement, on: canvas).writePNG(to: URL(fileURLWithPath: "\(output).\(index).png"))
            }
        }
    } else if arguments.first == "--check-warm-frames" || arguments.first == "--check-raw-frames" {
        let format: WarmPixelFormat = arguments[0] == "--check-raw-frames" ? .rawRGBX8 : .pngRGB8
        guard arguments.count > 2 else { throw Failure(Configuration.usage) }
        let canvas = try Canvas(argument: arguments[1])
        arguments.removeFirst(2)
        let transport = try WarmFrameTransport(configuration: Configuration(arguments), canvas: canvas,
                                                format: format)
        defer { transport.close() }
        for _ in 0..<3 {
            let frame = try transport.render(cancellation: Cancellation(), recordHash: true)
            print(frame.hash ?? "")
        }
    } else if arguments.first == "--check-frame" {
        guard arguments.count > 2 else { throw Failure(Configuration.usage) }
        // Offline transport/decoder check; doesn't open a window or contact the wallpaper agent.
        let canvas = try Canvas(argument: arguments[1])
        arguments.removeFirst(2)
        let frame = try Configuration(arguments).render(canvas: canvas, cancellation: Cancellation(), recordHash: true)
        print(frame.hash ?? "")
    } else {
        try MainActor.assumeIsolated {
            let layer = try Layer(Configuration(arguments))
            let app = NSApplication.shared
            guard app.setActivationPolicy(.accessory) else {
                throw Failure("cannot start a Dock-less desktop window")
            }
            app.delegate = layer
            withExtendedLifetime(layer) { app.run() }
            exit(layer.exitStatus)
        }
    }
} catch {
    note(String(describing: error))
    exit(1)
}
