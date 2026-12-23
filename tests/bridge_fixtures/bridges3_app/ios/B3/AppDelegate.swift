import UIKit

@objc class AppDelegate: UIResponder {
    override func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
    ) -> Bool {
        receiveBatteryLevel()
        return true
    }

    private func receiveBatteryLevel() {}
}
