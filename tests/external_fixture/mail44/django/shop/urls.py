from django.urls import path
from orders import views

urlpatterns = [
    path("orders/notify/", views.notify),
]
