import Foundation
import Darwin

@main
enum DisplayPlanChecks {
    static func main() throws {
        var count = 0
        func check(_ result: @autoclosure () -> Bool, _ message: String, line: UInt = #line) {
            count += 1
            precondition(result(), "Line \(line): \(message)")
        }
        let runtime = NSTemporaryDirectory()
        let canonical = realpath(runtime, nil)!
        defer { free(canonical) }
        let statusRoot = String(cString: canonical)
        let primaryReport = statusRoot + "/local.xplanet.desktop.status.plist"
        let alternateReport = statusRoot + "/local.xplanet.desktop.alt.status.plist"
        check(desktopStatusURL(primaryReport)?.path == primaryReport, "accept the launcher's POSIX-canonical runtime path")
        check(desktopStatusURL(alternateReport)?.path == alternateReport, "accept the private alternate-slot report")
        check(desktopStatusURL(statusRoot + "/unexpected.plist") == nil, "reject unrelated filenames")
        check(desktopStatusURL("/private/tmp/local.xplanet.desktop.status.plist") == nil, "reject paths outside the private runtime")
        let retina = try Canvas(width: 5120, height: 2880)
        let nonRetina = try Canvas(width: 1920, height: 1080)
        let portrait = try Canvas(width: 1080, height: 1920)
        let primary = DisplayTarget(id: "primary-uuid", canvas: retina)
        let external = DisplayTarget(id: "external-uuid", canvas: nonRetina)
        let third = DisplayTarget(id: "third-uuid", canvas: retina)
        let rotated = DisplayTarget(id: external.id, canvas: portrait)
        check(retina.argument == "5120x2880", "use drawable pixels (not 2560x1440 points)")
        check((try? Canvas(width: 0, height: 480)) == nil, "zero dimensions rejected")
        let uhd = try Canvas(width: 7680, height: 4320)
        check(uhd.pixels == Canvas.nativeRenderPixelLimit, "native UHD is admitted")
        check(uhd.oneShotPNGByteLimit == 128 * 1024 * 1024, "UHD gets the larger one-shot envelope")
        check(retina.oneShotPNGByteLimit == 64 * 1024 * 1024, "existing canvases keep their envelope")
        check((try? Canvas(width: 7680, height: 4321)) == nil, "one extra UHD row exceeds the cap")
        check((try? Canvas(argument: "7680x3240")) != nil, "scaled ultrawide backing can render natively")
        let ultrawide = try Canvas(argument: "7680x3240", forComposition: true)
        check(ultrawide.pixels == 24_883_200, "large backing is valid for an explicit placement")
        check((try? Canvas(argument: "7680x4320", forComposition: true)) != nil, "8K placement backing fits")
        check((try? Canvas(argument: "8192x4500", forComposition: true)) == nil, "composition cap stays bounded")
        let native = try Canvas.desktop(backingWidth: 7680, backingHeight: 4320,
                                        logicalWidth: 3840, logicalHeight: 2160,
                                        placed: false, nativeUHD: true)
        check(native == uhd, "explicit UHD policy can use native backing")
        let filled = try Canvas.desktop(backingWidth: 7680, backingHeight: 3240,
                                        logicalWidth: 3840, logicalHeight: 1620, placed: false)
        check(filled.argument == "3840x1620", "oversized backing fills at the legacy logical raster size")
        let placed = try Canvas.desktop(backingWidth: 7680, backingHeight: 3240,
                                        logicalWidth: 3840, logicalHeight: 1620, placed: true)
        check(placed == ultrawide, "explicit placement still uses backing pixels")
        let normal = try Canvas.desktop(backingWidth: 5120, backingHeight: 2880,
                                        logicalWidth: 2560, logicalHeight: 1440, placed: false)
        check(normal == retina, "backing size remains the default under budget")
        check((try? Canvas.desktop(backingWidth: 8192, backingHeight: 4320,
                                   logicalWidth: 8192, logicalHeight: 4320, placed: false)) == nil,
              "logical fallback cannot bypass render budget")
        var mixedUHD = DisplayPlan()
        let uhda = DisplayTarget(id: "uhd", canvas: uhd)
        let fourK = DisplayTarget(id: "4k", canvas: try Canvas(argument: "3840x2160"))
        mixedUHD.reconcile([uhda, fourK])
        check(mixedUHD.targets == [uhda, fourK], "mixed UHD and 4K fit the existing retention cap")
        var placementPlan = DisplayPlan()
        check(placementPlan.reconcile([DisplayTarget(id: "ultrawide", canvas: ultrawide), primary]),
              "placed display can share the existing composition budget")
        check(placementPlan.targets.count == 2, "combined 39.6 MP stays within the 48 MP retention cap")

        check((try? Canvas(argument: "32768x32768")) == nil, "oversize dimensions rejected")
        check((try? Canvas(argument: "1x2x3")) == nil, "malformed dimensions rejected")

        var plan = DisplayPlan()
        check(plan.next() == nil, "empty inventory has no work")
        check(plan.reconcile([primary, external, third]), "inventory changed")
        check(!plan.reconcile([primary, external, third]), "identical inventory stays stable")
        let first = plan.next()!
        check(first.ids == [primary.id, third.id] && first.canvas == retina, "share one 5K render")
        check(plan.next() == nil, "exactly one render in flight")
        plan.requestRefresh()
        plan.requestRefresh()
        check(plan.complete(first), "publish valid first render")
        let second = plan.next()!
        check(second.ids == [external.id] && second.canvas == nonRetina, "render 1x screen separately")
        check(!plan.complete(first), "duplicate completion cannot clear current render")
        check(plan.active == second, "current render still tracked")
        check(plan.complete(second), "publish valid secondary frame")
        check(plan.passes == 1, "two canvases form one pass")
        let followUp = plan.next()!
        check(plan.passes == 2, "repeated timer requests coalesce into one follow-up")

        check(plan.reconcile([primary, rotated]), "rotation and unplug replace inventory")
        check(plan.next() == nil, "no restart until cancelled work is reaped")
        check(!plan.complete(followUp), "unplugged display cannot receive stale frame")
        let resized1 = plan.next()!
        check(resized1.ids == [primary.id], "removed display not in new render")
        check(plan.complete(resized1), "primary renders after reconcile")
        let resized2 = plan.next()!
        check(resized2.ids == [external.id] && resized2.canvas == portrait, "stable ID, rotated pixel size")
        check(plan.complete(resized2), "new secondary frame accepted")
        check(plan.next() == nil, "invalidated work and refresh queue are drained")

        plan.requestRefresh()
        let beforeSleep = plan.next()!
        check(plan.sleep(.system), "system sleep starts suspension")
        check(!plan.sleep(.system), "duplicate sleep does not change state")
        check(plan.sleep(.screens), "display sleep also tracked")
        check(!plan.complete(beforeSleep), "sleep invalidates in-flight frame")
        check(!plan.wake(.system), "do not render until screen sleep clears")
        check(!plan.isAwake && plan.next() == nil, "no work while displays asleep")
        check(plan.wake(.screens), "resume after both sleep holds clear")
        let afterSleep = plan.next()!
        check(afterSleep.epoch != beforeSleep.epoch, "wake creates a fresh generation")
        check(!plan.complete(beforeSleep), "late abort cannot affect post-wake work")
        check(plan.complete(afterSleep), "post-wake frame can publish")

        // Losing the entire inventory drops old tickets and leaves a new
        // refresh pending until an eligible screen reconnects.
        let pendingSecondary = plan.next()!
        check(plan.reconcile([]), "disconnect all displays")
        check(!plan.complete(pendingSecondary), "reject completion for disconnected last display")
        check(plan.next() == nil, "never run without targets")
        check(plan.reconcile([external]), "rediscover independent display")
        let reconnected = plan.next()!
        check(reconnected.ids == [external.id] && reconnected.canvas == nonRetina, "reconnect renders current size")
        check(plan.complete(reconnected), "reconnect completion accepted")
        plan.invalidate()
        check(plan.next() != nil, "topology notification can refresh even if backing stays identical")

        let aspect = try Canvas(argument: "2x1")
        let ultrawideFit = try CenteredFit(aspect: aspect, canvas: ultrawide,
                                           logicalWidth: 3840, logicalHeight: 1620)
        check(ultrawideFit.placementArgument == "6480x3240+600+0" && ultrawideFit.labelScaleMilli == 2000,
              "Ultrawide uses full height, equal side margins, and 2x glyph pixels")
        let fourKCanvas = fourK.canvas
        let at1x = try CenteredFit(aspect: aspect, canvas: fourKCanvas,
                                  logicalWidth: 3840, logicalHeight: 2160)
        let at2x = try CenteredFit(aspect: aspect, canvas: fourKCanvas,
                                  logicalWidth: 1920, logicalHeight: 1080)
        check(at1x.placementArgument == "3840x1920+0+120", "narrow display is letterboxed, not cropped")
        check(at1x.source == at2x.source && at1x.labelScaleMilli == 1000 && at2x.labelScaleMilli == 2000,
              "equal rasters do not imply equal glyph pixel sizes")
        let oneX = DisplayTarget(id: "1x", canvas: fourKCanvas, fit: at1x)
        let twoX = DisplayTarget(id: "2x", canvas: fourKCanvas, fit: at2x)
        let oneXClone = DisplayTarget(id: "1x-clone", canvas: fourKCanvas, fit: at1x)
        var mixedDPI = DisplayPlan()
        check(mixedDPI.reconcile([oneX, twoX, oneXClone]), "accept mixed DPI and identical-layout clone")
        let plain = mixedDPI.next()!
        check(plain.ids == [oneX.id, oneXClone.id], "share only identical layout and typography")
        check(mixedDPI.complete(plain), "present the 1x frame")
        let oldTwoX = mixedDPI.next()!
        check(oldTwoX.ids == [twoX.id], "same backing with another scale needs another frame")
        let changedTwoX = DisplayTarget(id: twoX.id, canvas: fourKCanvas, fit: at1x)
        check(mixedDPI.reconcile([oneX, changedTwoX, oneXClone]), "scale changed without a raster resize")
        check(!mixedDPI.complete(oldTwoX), "stale DPI ticket cannot publish")
        check(mixedDPI.next()?.ids == [oneX.id, twoX.id, oneXClone.id], "equal resolved layouts can share again")

        var limited = DisplayPlan()
        limited.reconcile([primary, external])
        var ticket = limited.next(attemptLimit: 1)!
        check(limited.complete(ticket), "bounded preview renders first canvas")
        ticket = limited.next(attemptLimit: 1)!
        check(limited.complete(ticket), "bounded preview renders second canvas in same pass")
        limited.requestRefresh()
        check(limited.next(attemptLimit: 1) == nil, "limit prevents another pass")

        // Budget is on distinct images, not simply screen count.
        var budget = DisplayPlan()
        let one = DisplayTarget(id: "1", canvas: try Canvas(width: 6000, height: 4000))
        let two = DisplayTarget(id: "2", canvas: try Canvas(width: 4800, height: 5000))
        let three = DisplayTarget(id: "3", canvas: try Canvas(width: 4000, height: 6000))
        let clone = DisplayTarget(id: "4", canvas: two.canvas)
        budget.reconcile([one, two, three, clone, one])
        check(budget.targets.map(\.id) == ["1", "2", "4"], "oversized mixed set omitted, identical size still admitted")
        budget.reconcile((1...20).map { DisplayTarget(id: String($0), canvas: retina) })
        check(budget.targets.count == DisplayPlan.displayLimit, "cap bounds windows even when images share")

        var batch = FirstDisplayBatch<Int>()
        var replacementPlan = DisplayPlan()
        replacementPlan.reconcile([primary, external])
        let expected = Set(replacementPlan.targets.map(\.key))

        let a = replacementPlan.next()!
        check(batch.stage(42, a, pass: replacementPlan.passes, expected: expected) == nil, "first canvas is held")
        check(replacementPlan.complete(a), "finished first canvas")
        let b = replacementPlan.next()!
        batch.reject(b, pass: replacementPlan.passes)
        check(batch.stage(91, b, pass: replacementPlan.passes, expected: expected) == nil,
              "a failed pass cannot acknowledge a replacement")
        check(replacementPlan.complete(b), "finished failed canvas")

        replacementPlan.requestRefresh()
        let a2 = replacementPlan.next()!
        check(batch.stage(43, a2, pass: replacementPlan.passes, expected: expected) == nil, "second pass waits")
        check(replacementPlan.complete(a2), "finished second pass first canvas")
        let b2 = replacementPlan.next()!
        let complete = batch.stage(92, b2, pass: replacementPlan.passes, expected: expected)
        check(complete == [a2.key: 43, b2.key: 92], "only complete same-pass frames may publish")
        check(replacementPlan.complete(b2), "finished second pass second canvas")

        replacementPlan.requestRefresh()
        let a3 = replacementPlan.next()!
        check(batch.stage(44, a3, pass: replacementPlan.passes, expected: expected) == nil, "third pass waits")
        check(replacementPlan.complete(a3), "finished stale canvas generation")
        replacementPlan.invalidate()
        let replacement = replacementPlan.next()!
        check(replacement.epoch != a3.epoch, "mode change invalidates pending batch")
        check(batch.stage(45, replacement, pass: replacementPlan.passes, expected: expected) == nil,
              "stale frames cannot complete after invalidation")

        print("PASS: \(count) display planning assertions")
    }
}
