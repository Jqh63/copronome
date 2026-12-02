"""Révoque le lien iCal d'un compte quand ses moyens d'accès changent : un
lien créé par qui a tenu la session ne doit pas survivre à la reprise du
compte (mot de passe changé ou réinitialisé, second facteur retiré)."""

from allauth.account import signals as compte
from allauth.mfa import signals as mfa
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
