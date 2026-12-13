"""Utilitaires partagés des tests : dates futures et fabrique d'utilisateurs."""

from datetime import datetime, timedelta, timezone

from app import services
from app.db import connect

_counter = 0


def future(days: int = 7, hour: int = 16, minute: int = 0) -> str:
    """Date ISO dans le futur (les créneaux passés sont refusés par le métier)."""
    dt = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=days)
    return dt.replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat()


def make_user(conn, role: str = "eleve", nom: str = "Utilisateur Test"):
    """Crée un compte et renvoie sa ligne ``users`` (comme le ferait l'API)."""
    global _counter
    _counter += 1
    result = services.register(
        conn, email=f"user{_counter}@exemple.fr", nom=nom,
        password="motdepasse-test", role=role)
    return conn.execute(
        "SELECT * FROM users WHERE id = ?", (result["utilisateur"]["id"],)).fetchone()


def make_tutor(conn, matiere="Mathématiques", niveau="3ème", tarif_h=20,
               ville="Paris", nom="Tuteur Test"):
    """Crée un tuteur avec profil publié."""
    user = make_user(conn, role="tuteur", nom=nom)
    services.upsert_tutor_profile(
        conn, user, matiere=matiere, niveau=niveau, tarif_h=tarif_h, ville=ville)
    return user


def make_slot(conn, tutor, days: int = 7, hour: int = 16, duration_h: int = 1):
    debut = datetime.fromisoformat(future(days=days, hour=hour))
    return services.create_slot(
        conn, tutor, debut=debut.isoformat(),
        fin=(debut + timedelta(hours=duration_h)).isoformat(), lieu="Paris")
