from allauth.account.decorators import secure_admin_login
from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from copro import views as copro_views
from copronome import views
from echeances import carnet as vues_carnet

# La connexion à l'admin passe par allauth (second facteur compris).
admin.site.login = secure_admin_login(admin.site.login)

urlpatterns = [
    path("", views.accueil, name="accueil"),
    path("sante/", views.sante, name="sante"),
    path("envoi-autorise/", views.envoi_autorise, name="envoi_autorise"),
    path("aide/", views.aide, name="aide"),
    path("donnees-personnelles/", views.donnees_personnelles, name="donnees_personnelles"),
    # Ancienne adresse du lexique (liens déjà envoyés) : l'ancre suit la redirection.
    path("mots/", RedirectView.as_view(pattern_name="aide"), name="mots"),
    path("lots/", copro_views.liste_lots, name="lots"),
    path("proprietaires/", include("copro.urls_proprietaires")),
    path("copropriete/", copro_views.identite, name="identite"),
    path("incidents/", include("incidents.urls")),
    path("signalements/", include("incidents.urls_signalements")),
    path("documents/", include("documents.urls")),
    path("echeances/", include("echeances.urls")),
    path("carnet/", vues_carnet.page, name="carnet"),
    path("eau/", include("eau.urls")),
    path("agenda/", include("agenda.urls")),
    path("journal/", include("audit.urls")),
    path("historique/", include("historique.urls")),
    path("invitation/", include("acces.urls")),
    path("membres/", include("acces.urls_membres")),
    path("compte/", include("allauth.urls")),
    path("admin/", admin.site.urls),
]

if settings.MODULE_AG:
    urlpatterns.append(path("assemblees/", include("ag.urls")))
