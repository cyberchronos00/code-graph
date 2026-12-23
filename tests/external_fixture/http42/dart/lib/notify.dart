import 'package:http/http.dart' as http;

Future<void> pingStripe() async {
  await http.get(Uri.parse('https://api.stripe.com/v1/charges'));
}

Future<void> pingPlain() async {
  await http.get(Uri.parse('http://legacy.example/status'));
}
