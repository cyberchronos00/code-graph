import Foundation

func pingStripe() {
    let url = URL(string: "https://api.stripe.com/v1/charges")!
    URLSession.shared.dataTask(with: url).resume()
}

func pingPlain() {
    let url = URL(string: "http://legacy.example/status")!
    URLSession.shared.dataTask(with: url).resume()
}
