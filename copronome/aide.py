"""Aide pédagogique dans les gabarits (`{% load aide %}`).

`explication_compte` : la phrase d'explication des pages de compte d'allauth,
dont on ne recopie pas les gabarits.
"""

from django import template
from django.utils.html import format_html

register = template.Library()


EXPLICATIONS_COMPTE = {
    "account_login": "Saisissez l'adresse mail et le mot de passe choisis à la création de votre compte. "
    "Si vous avez enregistré une clé d'accès, le bouton du bas suffit.",
    "account_logout": "Pensez à vous déconnecter sur un ordinateur partagé.",
    "account_reset_password": "Indiquez votre adresse mail : vous recevrez un lien pour choisir "
    "un nouveau mot de passe.",
    "account_email": "L'adresse mail qui sert à vous connecter et à recevoir les rappels.",
    "account_change_password": "Choisissez un nouveau mot de passe ; il faudra ensuite vous reconnecter.",
    "account_reauthenticate": "Par sécurité, confirmez votre mot de passe avant de continuer.",
    "mfa_index": "Pour protéger les données de la copropriété, un second facteur est demandé en plus "
    "du mot de passe. Le plus simple : une clé d'accès sur votre téléphone (« Ajouter »). "
    "Sinon, une application d'authentification (« Activer »).",
    "mfa_authenticate": "Ouvrez votre application d'authentification et saisissez le code à 6 chiffres "
    "affiché pour Copronome, ou utilisez votre clé d'accès.",
    "mfa_reauthenticate": "Par sécurité, confirmez votre second facteur avant de continuer.",
    "mfa_activate_totp": "Dans votre application d'authentification, ajoutez un compte en scannant "
    "le code ci-dessous (ou en recopiant la clé), puis saisissez le code à 6 chiffres qu'elle affiche.",
    "mfa_add_webauthn": "Donnez un nom à cette clé (par exemple « Mon téléphone »), puis suivez "
    "les indications de votre appareil.",
    "mfa_view_recovery_codes": "Ces codes de secours servent si vous perdez votre téléphone : "
    "imprimez-les ou notez-les, et rangez-les en lieu sûr. Chaque code ne sert qu'une fois.",
}


@register.simple_tag(takes_context=True)
def explication_compte(context):
    correspondance = getattr(context.get("request"), "resolver_match", None)
    texte = EXPLICATIONS_COMPTE.get(getattr(correspondance, "url_name", None))
    return format_html('<p class="explication">{}</p>', texte) if texte else ""
