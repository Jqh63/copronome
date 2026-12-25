from django.urls import path

from acces import views_membres as views

app_name = "membres"
urlpatterns = [
    path("", views.liste, name="liste"),
    path("inviter/", views.inviter, name="inviter"),
    path("invitation/<int:pk>/renvoyer/", views.renvoyer, name="renvoyer"),
    path("invitation/<int:pk>/annuler/", views.annuler, name="annuler"),
    path("acces/<int:pk>/retirer/", views.retirer, name="retirer"),
]
