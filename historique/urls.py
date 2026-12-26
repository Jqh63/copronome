from django.urls import path

from historique import views

app_name = "historique"
urlpatterns = [
    path("", views.liste, name="liste"),
    path("<int:numero>/", views.detail, name="detail"),
    path("<int:numero>/annuler/", views.defaire, name="defaire"),
]
