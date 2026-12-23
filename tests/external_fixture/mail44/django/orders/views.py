from django.core.mail import send_mail


def notify(request):
    send_mail("Hi", "body", "from@django.example", ["to@django.example"])
    return "ok"
