// lidwatch: lid-close takeover for mobile agents (Ash, 2026-12-14). Runs as launchd
// org.mgr.lidwatch. When the laptop is about to sleep it runs `twin.py lidclose` and holds
// sleep off until that finishes (macOS waits up to 30 s for an answer); when it wakes it
// starts `twin.py lidopen` (which checks the lid is open before moving anyone back).
// Build: swiftc -O -o lidwatch lidwatch.swift (launchd/install.sh lidwatch does it).
import Foundation
import IOKit
import IOKit.pwr_mgt

let home = FileManager.default.homeDirectoryForCurrentUser.path
let twin = home + "/projects/mgr/mobile/twin.py"
let canSleep: UInt32 = 0xE000_0270, willSleep: UInt32 = 0xE000_0280, poweredOn: UInt32 = 0xE000_0300
var root: io_connect_t = 0

func log(_ s: String) {
    let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd HH:mm:ss"
    print("\(f.string(from: Date())) lidwatch: \(s)"); fflush(stdout)
}

func twinRun(_ cmd: String, wait: Double?) {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
    p.arguments = [twin, cmd]
    do { try p.run() } catch { log("couldn't start twin.py \(cmd): \(error)"); return }
    guard let wait = wait else { return }
    let end = Date().addingTimeInterval(wait)
    while p.isRunning && Date() < end { usleep(200_000) }
    if p.isRunning { log("twin.py \(cmd) still running after \(Int(wait)) s; letting the Mac sleep") }
}

let callback: IOServiceInterestCallback = { _, _, type, arg in
    switch type {
    case canSleep:
        IOAllowPowerChange(root, Int(bitPattern: arg))
    case willSleep:
        log("going to sleep")
        twinRun("lidclose", wait: 26)
        IOAllowPowerChange(root, Int(bitPattern: arg))
    case poweredOn:
        log("awake")
        twinRun("lidopen", wait: nil)
    default:
        break
    }
}

var port: IONotificationPortRef?
var notifier: io_object_t = 0
root = IORegisterForSystemPower(nil, &port, callback, &notifier)
guard root != 0, let port = port else { log("IORegisterForSystemPower failed"); exit(1) }
CFRunLoopAddSource(CFRunLoopGetCurrent(), IONotificationPortGetRunLoopSource(port).takeUnretainedValue(), .defaultMode)
log("watching for sleep and wake")
CFRunLoopRun()
