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
    path("resolution/<int:pk>/", views.modifier_resolution, name="modifier_resolution"),
    path("resolution/<int:pk>/deplacer/", views.deplacer_resolution, name="deplacer_resolution"),
    path("resolution/<int:pk>/supprimer/", views.supprimer_resolution, name="supprimer_resolution"),
]
