// Nook on your iPhone: the view-only pages that Nook on your Mac already serves to phones,
// behind Face ID. What they show and allow is decided there, so this app rarely has to change.
import SwiftUI

@main
struct NookApp: App {
    var body: some Scene { WindowGroup { Root() } }
}

struct Root: View {
    @StateObject private var browser = Browser()
    @StateObject private var lock = Lock()
    @Environment(\.scenePhase) private var phase

    var body: some View {
        ZStack {
            Color.surface.ignoresSafeArea()
            WebPage(view: browser.view)
                .ignoresSafeArea(edges: .bottom)
                .opacity(browser.problem == nil ? 1 : 0)
            if let problem = browser.problem {
                Message(title: problem.title, text: problem.text, button: "Try again", act: browser.load)
            }
        }
        .accessibilityHidden(lock.locked)
        .overlay {
            // Also covers the picture that iOS keeps for the app switcher.
            if lock.locked || phase != .active {
                ZStack {
                    Color.surface.ignoresSafeArea()
                    if lock.locked && !lock.asking && phase == .active {
                        Message(title: "Nook is locked", text: lock.trouble, button: "Unlock", act: lock.open)
                    } else {
                        Mark()
                    }
                }
            }
        }
        .onChange(of: phase, initial: true) { _, now in
            if now == .background { lock.left() }
            if now == .active {
                lock.back()
                if browser.problem != nil { browser.load() }
            }
        }
    }
}

struct Mark: View {
    var body: some View {
        Image("Mark").resizable().frame(width: 72, height: 72).accessibilityHidden(true)
    }
}

struct Message: View {
    let title: String, text: String, button: String, act: () -> Void

    var body: some View {
        VStack(spacing: 16) {
            Mark()
            Text(title).font(.title3.weight(.semibold)).accessibilityAddTraits(.isHeader)
            if !text.isEmpty { Text(text).foregroundStyle(.secondary) }
            Button(action: act) { Text(button).frame(maxWidth: .infinity, minHeight: 32) }
                .buttonStyle(.borderedProminent)
                .padding(.top, 4)
        }
        .multilineTextAlignment(.center)
        .frame(maxWidth: 320)
        .padding(24)
    }
}

extension Color {
    /// The colour of the bar at the top of Nook's pages, so the two meet without an edge.
    static let surface = Color(UIColor { $0.userInterfaceStyle == .dark
        ? UIColor(red: 29 / 255, green: 33 / 255, blue: 43 / 255, alpha: 1) : .white })
}
