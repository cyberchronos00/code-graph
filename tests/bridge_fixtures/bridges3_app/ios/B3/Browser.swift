import Foundation

enum BrowserEvent {
    case loaded, finished
    var listenerEvent: String {
        switch self {
        case .loaded:
            return "browserPageLoaded"
        case .finished:
            return "browserFinished"
        }
    }
}

@objc(Browser)
public class BrowserPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "Browser"
    public let jsName = "Browser"
    public let pluginMethods: [CAPPluginMethod] = []

    func handle(_ event: BrowserEvent) {
        if event == .finished {
            notifyListeners(event.listenerEvent, data: nil)
        }
    }

    func sendNamed(_ eventName: String) {
        sendEvent(withName: eventName, body: nil)
    }

    func ping() {
        sendNamed("SplitViewChanged")
    }
}
