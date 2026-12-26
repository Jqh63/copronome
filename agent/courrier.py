"""Relais mail du contrôle : compte les envois, n'en laisse partir aucun."""

from django.core.mail.backends.base import BaseEmailBackend

captures = []


class Capture(BaseEmailBackend):
    def send_messages(self, messages):
        captures.extend(messages)
        return len(messages)
