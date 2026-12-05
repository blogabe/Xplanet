// GPL-2.0-or-later. See COPYING.
import Darwin
import Foundation

@main
struct RefreshChecks {
    static func main() throws {
        let dir = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        let fm = FileManager.default
        let targetA = dir.appending(path: "earth-A")
        let targetB = dir.appending(path: "earth-B")
        let selected = dir.appending(path: "earth")
        let cloud = dir.appending(path: "cloud")
        let replacement = dir.appending(path: "replacement")
        let a = Data("first".utf8)
        let b = Data("other".utf8)
        for (url, bytes) in [(targetA,a), (targetB,b), (cloud,a), (replacement,b)] {
            try bytes.write(to: url)
            try fm.setAttributes([.modificationDate: Date(timeIntervalSince1970: 1_600_000_000)], ofItemAtPath: url.path)
        }
        try fm.createSymbolicLink(at: selected, withDestinationURL: targetA)
        func identities() -> [String: FileIdentity] {
            ["earth": FileIdentity.read(selected.path)!, "cloud": FileIdentity.read(cloud.path)!]
        }
        let original = identities()
        var policy = RefreshPolicy(nominal: 300, floor: 10, retryDelay: 20)
        func due(_ t: Double, _ speed: Double? = nil, _ awake: Bool = true, _ busy: Bool = false) -> Bool {
            policy.due(at: t, awake: awake, rendering: busy, motionPixelsPerSecond: speed, assets: identities())
        }
        assert(!due(0, nil, false))
        assert(!due(0, nil, true, true))
        assert(due(0))
        policy.displayed(at: 0, assets: original)
        assert(!due(299))
        assert(due(300))
        assert(!due(16, 5120 / 86400))
        assert(due(17, 5120 / 86400))
        try fm.removeItem(at: selected)
        try fm.createSymbolicLink(at: selected, withDestinationURL: targetB)
        assert(!due(9))
        assert(due(10))
        policy.displayed(at: 10, assets: identities())
        let beforeCloud = identities()["cloud"]!
        assert(rename(replacement.path, cloud.path) == 0)
        let afterCloud = identities()["cloud"]!
        assert(afterCloud.size == beforeCloud.size)
        assert(afterCloud.mtimeSeconds == beforeCloud.mtimeSeconds && afterCloud.mtimeNanos == beforeCloud.mtimeNanos)
        assert(afterCloud.inode != beforeCloud.inode)
        assert(due(20))
        policy.failed(at: 20)
        assert(!due(39))
        assert(due(40))
        policy.displayed(at: 40, assets: identities())
        assert(!due(59))
        policy.invalidate()
        assert(!due(49))
        assert(due(50))
        print("PASS: refresh floor, ceiling, no work asleep/busy, one-pixel timing, monthly symlink, same-size/same-mtime cloud, failed-refresh backoff")

        let watch = RefreshWatch(setting: "earth\ncloud\nearth", scene: dir)!
        assert(watch.paths.count == 2)
        assert(watch.snapshot().count == 2)
        try fm.removeItem(at: selected)
        try fm.createSymbolicLink(at: selected, withDestinationURL: URL(fileURLWithPath: "/etc/hosts"))
        assert(watch.snapshot().count == 1)
        assert(RefreshWatch(setting: "../elsewhere", scene: dir) == nil)
        assert(RefreshWatch(setting: "/absolute", scene: dir) == nil)
        assert(RefreshWatch(setting: "double//slash", scene: dir) == nil)
        let earth = ["-projection", "rectangular", "-target=earth", "-latitude", "0", "-longitude", "-17"]
        assert(RectangularEarthMotion.supports(earth))
        assert(!RectangularEarthMotion.supports(earth + ["-date=20261204.034200"]))
        assert(!RectangularEarthMotion.supports(earth + ["-origin", "moon"]))
        assert(!RectangularEarthMotion.supports(earth + ["-localtime", "12"]))
        assert(!RectangularEarthMotion.supports(earth + ["-target", "moon"]))
        let speed = RectangularEarthMotion.pixelsPerSecond(canvas: try Canvas(width: 5120, height: 2160))
        assert(16 * speed < 1 && 17 * speed >= 1)
    }
}
