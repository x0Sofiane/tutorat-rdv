"""Données de démonstration fictives : ``python3 -m app.seed [--db FICHIER]``.

Crée 3 tuteurs et 1 élève fictifs (mot de passe de démo : ``demo1234``,
à ne jamais utiliser hors démo locale), leurs profils et des créneaux
récurrents dans les semaines à venir. Idempotent : relancer le script
ne duplique pas les comptes.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

from . import services
from .db import connect
from .errors import ConflictError

DEMO_PASSWORD = "demo1234"  # démo locale uniquement, documenté dans le README

TUTORS = [
    ("lea.tuteur@exemple.fr", "Léa Martin", "Mathématiques", "3ème", 20, "Paris",
     "Préparation au brevet, algèbre et géométrie."),
    ("karim.tuteur@exemple.fr", "Karim Benali", "Physique-Chimie", "Terminale", 25, "Paris",
     "Mécanique, électricité et chimie organique."),
    ("sofia.tuteur@exemple.fr", "Sofia Rossi", "Anglais", "Seconde", 18, "en ligne",
     "Conversation et grammaire, tous niveaux collège/lycée."),
]


def seed(db_path: str = "tutorat.db") -> None:
    conn = connect(db_path)
    # Premier créneau : demain à 16 h UTC, puis chaque semaine pendant 6 semaines.
    start = (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1)).replace(
        hour=16, minute=0, second=0, microsecond=0)
    for i, (email, nom, matiere, niveau, tarif, ville, bio) in enumerate(TUTORS):
        try:
            result = services.register(
                conn, email=email, nom=nom, password=DEMO_PASSWORD, role="tuteur")
            user_id = result["utilisateur"]["id"]
        except ConflictError:
            print(f"· {email} existe déjà, ignoré")
            continue
        user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        services.upsert_tutor_profile(
            conn, user, matiere=matiere, niveau=niveau, tarif_h=tarif,
            ville=ville, bio=bio)
        services.generate_recurring_slots(
            conn, user, premier_debut=(start + timedelta(days=i)).isoformat(),
            duree_minutes=90, semaines=6, lieu=ville)
        print(f"✓ tuteur {nom} ({matiere}) + 6 créneaux")
    try:
        services.register(conn, email="eleve@exemple.fr", nom="Élève Démo",
                          password=DEMO_PASSWORD, role="eleve")
        print("✓ élève eleve@exemple.fr")
    except ConflictError:
        print("· eleve@exemple.fr existe déjà, ignoré")
    conn.close()
    print(f"\nComptes de démo (mot de passe : {DEMO_PASSWORD}) — démo locale uniquement.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Données de démonstration Tutorat RDV")
    parser.add_argument("--db", default="tutorat.db")
    seed(parser.parse_args().db)
