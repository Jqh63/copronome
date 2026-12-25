# Essai de comptabilité : Diacamma Syndic (GPL-3.0, https://www.diacamma.org), sans image officielle.
# Séparé de Copronome : aucun code, aucune donnée ni aucun réseau en commun.
# Contexte de build : ce dossier seul. Base épinglée comme celle de l'app.
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# cairo : PDF ; langue fr_FR : l'application plante sans elle.
RUN apt-get update -qq \
    && apt-get install -y -qq --no-install-recommends libcairo2 locales \
    && rm -rf /var/lib/apt/lists/* \
    && localedef -i fr_FR -f UTF-8 fr_FR.UTF-8 \
    && useradd --system --uid 10002 --no-create-home --shell /usr/sbin/nologin essai \
    && install -d -m 700 -o essai -g essai /srv/essai

COPY requirements.txt /app/
# --no-deps : PyQt6 (interface de bureau) est retiré de la liste. Trois paquets n'existent qu'en source.
RUN pip install --require-hashes --no-deps --only-binary :all: \
      --no-binary odfpy,dkimpy,mimetypes-magic -r /app/requirements.txt
COPY gerer.py /app/

ENV LC_ALL=fr_FR.UTF-8 TZ=Europe/Paris HOME=/tmp
USER essai
EXPOSE 8123
ENTRYPOINT ["python", "/app/gerer.py"]
CMD ["web"]
