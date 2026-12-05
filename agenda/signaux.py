"""Révoque le lien iCal d'un compte quand ses moyens d'accès changent : un
lien créé par qui a tenu la session ne doit pas survivre à la reprise du
compte (mot de passe changé ou réinitialisé, second facteur retiré).

Les signaux allauth ne couvrent que les parcours de l'utilisateur ; la
reprise par l'opérateur (admin Django, `manage.py changepassword`,
suppression d'un second facteur dans l'admin) passe par le modèle : d'où
les récepteurs pre_save et post_delete, quel que soit le chemin.

Angles morts connus : `QuerySet.update(password=…)` n'émet aucun signal
(aucun code de l'application ne l'emploie), ni une affectation directe d'un
hash (`user.password = …`) ; la mise à niveau du hash au login ne révoque
rien, c'est voulu (le mot de passe n'a pas changé)."""

from allauth.account import signals as compte
from allauth.mfa import signals as mfa
from allauth.mfa.models import Authenticator
from django.conf import settings
from django.db.models.signals import post_delete, pre_save
from django.dispatch import receiver

from agenda.models import JetonAgenda


def _revoquer(user):
    JetonAgenda.objects.filter(utilisateur=user).delete()


@receiver(compte.password_changed, dispatch_uid="agenda_revoque_mdp_change")
def _mdp_change(sender, request, user, **kwargs):
    _revoquer(user)


@receiver(compte.password_reset, dispatch_uid="agenda_revoque_mdp_reinit")
def _mdp_reinit(sender, request, user, **kwargs):
    _revoquer(user)


@receiver(mfa.authenticator_removed, dispatch_uid="agenda_revoque_mfa_retrait")
def _mfa_retrait(sender, request, user, authenticator, **kwargs):
    _revoquer(user)


@receiver(pre_save, sender=settings.AUTH_USER_MODEL, dispatch_uid="agenda_revoque_mdp_modele")
def _mdp_modele(sender, instance, update_fields=None, **kwargs):
    if instance.pk is None or (update_fields is not None and "password" not in update_fields):
        return
    # Même critère que Django pour `password_changed` : un mot de passe en
    # clair vient d'être posé (set_password). La réécriture du hash au login
    # remet `_password` à None avant de sauver : ce n'est pas un changement.
    if getattr(instance, "_password", None) is None:
        return
    ancien = sender.objects.filter(pk=instance.pk).values_list("password", flat=True).first()
    if ancien is not None and ancien != instance.password:
        _revoquer(instance)


@receiver(post_delete, sender=Authenticator, dispatch_uid="agenda_revoque_mfa_supprime")
def _mfa_supprime(sender, instance, **kwargs):
    _revoquer(instance.user_id)
