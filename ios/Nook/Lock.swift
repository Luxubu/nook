// Asks for Face ID when the app opens, and again after a minute away.
import LocalAuthentication
import SwiftUI

@MainActor
final class Lock: ObservableObject {
    @Published private(set) var locked = true
    @Published private(set) var asking = false
    @Published private(set) var trouble = ""
    private var since: Date? = .distantPast     // when it was left; at the start, long ago

    func left() { since = Date() }

    func back() {
        // Face ID's own window also makes the app active again when it closes. That isn't coming back.
        guard let left = since else { return }
        since = nil
        // A clock that was set back counts as a long time away.
        if !(0..<60).contains(Date().timeIntervalSince(left)) { locked = true }
        if locked { open() }
    }

    func open() {
        guard !asking else { return }
        let context = LAContext()
        var error: NSError?
        // Face ID, or the phone's passcode when that doesn't work.
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else {
            if error?.code == LAError.passcodeNotSet.rawValue {
                locked = false      // a phone without a passcode has nothing to ask for
            } else {
                trouble = error?.localizedDescription ?? ""
            }
            return
        }
        asking = true
        Task {
            do {
                if try await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: "See your repos, runs and apps.") { locked = false }
                trouble = ""
            } catch let e as LAError where [.userCancel, .systemCancel, .appCancel].contains(e.code) {
                trouble = ""
            } catch {
                trouble = error.localizedDescription
            }
            asking = false
        }
    }
}
