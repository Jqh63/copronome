"""CI seulement : écrit sur la sortie standard une archive Diacamma d'un copropriétaire inventé."""

import os
import sys
from pathlib import Path

sys.path.insert(0, "/app")
RACINE = Path(os.environ["ESSAI_RACINE"])
import gerer  # noqa: E402

gerer.admin("add", "-n", "essai", "-p", "diacamma.syndic", "-d", "sqlite", "-m", gerer.MODULES)
os.environ["DJANGO_SETTINGS_MODULE"] = "essai.settings"
sys.path.insert(0, str(RACINE))
import django  # noqa: E402

django.setup()
from diacamma.accounting.models import Third  # noqa: E402
from diacamma.condominium.models import Owner  # noqa: E402
from lucterios.contacts.models import LegalEntity  # noqa: E402
from lucterios.CORE.models import LucteriosUser  # noqa: E402

# Second compte : le chargement doit le fermer.
LucteriosUser.objects.create_user("intrus", password="intrus-fictif", is_superuser=True)  # noqa: S106
personne = LegalEntity.objects.create(
    name="Les Tilleuls", address="1 place Fictive", postal_code="00000", city="Exempleville"
)
Owner.objects.create(third=Third.objects.create(contact=personne, status=0))
archive = RACINE / "jeu.lbkf"
gerer.admin("archive", "-n", "essai", "-f", str(archive))
sys.stdout.buffer.write(archive.read_bytes())
