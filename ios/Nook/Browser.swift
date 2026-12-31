// Shows Nook's pages, and only those: every other address opens in Safari.
import SwiftUI
import WebKit

struct WebPage: UIViewRepresentable {
    let view: WKWebView
    func makeUIView(context: Context) -> WKWebView { view }
    func updateUIView(_ view: WKWebView, context: Context) {}
}

@MainActor
final class Browser: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate {
    struct Problem { let title: String, text: String }

    @Published private(set) var problem: Problem?
    let view: WKWebView
    private let home: URL?

    override init() {
        // From ios/Local.xcconfig, so that nobody's address is in the code.
        let host = Bundle.main.object(forInfoDictionaryKey: "NookAddress") as? String ?? ""
        home = host.isEmpty ? nil : URL(string: "https://\(host)/")
        let setup = WKWebViewConfiguration()
        setup.applicationNameForUserAgent = "NookApp"
        view = WKWebView(frame: .zero, configuration: setup)
        super.init()
        view.navigationDelegate = self
        view.uiDelegate = self
        view.allowsBackForwardNavigationGestures = true
        view.isOpaque = false       // no white flash before the first page
        view.backgroundColor = .clear
        let pull = UIRefreshControl()
        pull.addAction(UIAction { [weak self] _ in self?.refresh() }, for: .valueChanged)
        view.scrollView.refreshControl = pull
        #if DEBUG
        view.isInspectable = true
        #endif
        load()
    }

    func load() {
        guard let home else {
            problem = Problem(title: "This app has no address yet", text: "Fill in ios/Local.xcconfig on your Mac and build it again.")
            return
        }
        view.load(URLRequest(url: view.url ?? home, timeoutInterval: 15))
    }

    private func refresh() {
        if view.url == nil { load() } else { view.reload() }
    }

    private func ours(_ url: URL) -> Bool {
        url.scheme == home?.scheme && url.host() == home?.host() && url.port == home?.port
    }

    private func ended(_ now: Problem?) {
        view.scrollView.refreshControl?.endRefreshing()
        problem = now
    }

    // MARK: where links go

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = action.request.url else { return .cancel }
        if ours(url) { return action.shouldPerformDownload ? .cancel : .allow }
        if action.navigationType == .linkActivated, ["http", "https"].contains(url.scheme) { await UIApplication.shared.open(url) }
        return .cancel
    }

    /// Links that ask for a new tab. There are no tabs here, so swiping back returns from them.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url, ours(url) { webView.load(action.request) }
        return nil
    }

    // MARK: when something goes wrong

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse) async -> WKNavigationResponsePolicy {
        // Tailscale answers by itself when the Mac is awake but Nook isn't running.
        if response.isForMainFrame, let http = response.response as? HTTPURLResponse, http.statusCode >= 500 {
            ended(Problem(title: "Nook isn't running", text: "Your Mac answers, but Nook on it doesn't."))
            return .cancel
        }
        return response.canShowMIMEType ? .allow : .cancel
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { ended(nil) }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { failed(error) }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { failed(error) }

    private func failed(_ error: Error) {
        view.scrollView.refreshControl?.endRefreshing()
        let e = error as NSError
        // Stopped by this app itself, or replaced by a newer page.
        if e.domain != NSURLErrorDomain || e.code == NSURLErrorCancelled { return }
        problem = Problem(title: "Can't reach your Mac", text: "Check that your Mac is awake and that Tailscale is on, on this iPhone too.")
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { refresh() }     // iOS needed the memory
}
