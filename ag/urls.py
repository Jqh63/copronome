from django.urls import path

from ag import views

app_name = "ag"
urlpatterns = [
    path("", views.liste, name="liste"),
    path("nouvelle/", views.creer, name="creer"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/modifier/", views.modifier, name="modifier"),
    path("<int:pk>/resolution/", views.ajouter_resolution, name="ajouter_resolution"),
    path("<int:pk>/demande/", views.demande, name="demande"),
    path("<int:pk>/convocation/", views.convocation, name="convocation"),
    path("<int:pk>/convocation/modifier/", views.modifier_convocation, name="modifier_convocation"),
    path("<int:pk>/vote-par-correspondance/", views.formulaire_vote, name="formulaire_vote"),
    path("<int:pk>/pouvoir/", views.pouvoir, name="pouvoir"),
    path("<int:pk>/envois/convocation/", views.envois_convocation, name="envois_convocation"),
    path("<int:pk>/envois/proces-verbal/", views.envois_proces_verbal, name="envois_proces_verbal"),
    path("envoi/<int:pk>/", views.modifier_envoi, name="modifier_envoi"),
    path("envoi/<int:pk>/effacer/", views.effacer_envoi, name="effacer_envoi"),
    path("<int:pk>/presence/", views.feuille, name="feuille"),
    path("<int:pk>/proces-verbal/", views.proces_verbal, name="proces_verbal"),
    path("<int:pk>/proces-verbal/modifier/", views.modifier_proces_verbal, name="modifier_proces_verbal"),
    path("<int:pk>/cloturer/", views.cloturer, name="cloturer"),
    path("<int:pk>/rouvrir/", views.rouvrir, name="rouvrir"),
    path("presence/<int:pk>/", views.participation, name="participation"),
    path("resolution/<int:pk>/vote/", views.voter, name="voter"),
    path("resolution/<int:pk>/vote/effacer/", views.effacer_vote, name="effacer_vote"),
    path("resolution/<int:pk>/reserves/", views.noter_reserves, name="noter_reserves"),
    path("resolution/<int:pk>/retrait/", views.noter_retrait, name="noter_retrait"),
    path("resolution/<int:pk>/", views.modifier_resolution, name="modifier_resolution"),
    path("resolution/<int:pk>/deplacer/", views.deplacer_resolution, name="deplacer_resolution"),
    path("resolution/<int:pk>/supprimer/", views.supprimer_resolution, name="supprimer_resolution"),
]
