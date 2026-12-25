from django.urls import path

from copro import views_proprietaires as views

app_name = "proprietaires"
urlpatterns = [
    path("", views.liste, name="liste"),
    path("importer/", views.importer, name="importer"),
    path("lot/<int:pk>/changer/", views.changer, name="changer"),
    path("lot/<int:pk>/annuler/", views.annuler, name="annuler"),
    path("personne/ajouter/", views.ajouter_personne, name="ajouter_personne"),
    path("personne/<int:pk>/", views.personne, name="personne"),
    path("personne/<int:pk>/modifier/", views.modifier_personne, name="modifier_personne"),
    path("personne/<int:pk>/supprimer/", views.supprimer_personne, name="supprimer_personne"),
]
