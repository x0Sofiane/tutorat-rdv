"""Base de données SQLite : schéma versionné et migrations.

Choix techniques
----------------
- ``sqlite3`` de la bibliothèque standard : aucune dépendance externe.
- Schéma versionné via ``PRAGMA user_version`` : chaque migration est une
  fonction numérotée, appliquée une seule fois, dans une transaction.
- Intégrité portée par la base elle-même (clés étrangères, ``UNIQUE``,
  ``CHECK``, index unique partiel sur les réservations confirmées) plutôt
  que par le seul code applicatif : même en cas de bug ou d'accès concurrent,
  la base refuse un double-booking.
- ``isolation_level=None`` (autocommit) : les transactions sont explicites
  (``BEGIN IMMEDIATE``) là où la logique métier en a besoin, notamment pour
  la réservation. Voir :mod:`app.services`.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 2

_MIGRATION_1 = """
CREATE TABLE users (
    id            INTEGER PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    nom           TEXT NOT NULL CHECK (length(trim(nom)) >= 2),
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('eleve', 'tuteur', 'admin')),
    cree_le       TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expire_le  TEXT NOT NULL,
    cree_le    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX idx_sessions_user ON sessions(user_id);

CREATE TABLE tutor_profiles (
    user_id  INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    matiere  TEXT NOT NULL CHECK (length(trim(matiere)) >= 2),
    niveau   TEXT NOT NULL CHECK (length(trim(niveau)) >= 2),
    tarif_h  REAL NOT NULL CHECK (tarif_h >= 0 AND tarif_h <= 500),
    ville    TEXT NOT NULL DEFAULT '',
    bio      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_profiles_matiere ON tutor_profiles(matiere COLLATE NOCASE);
CREATE INDEX idx_profiles_niveau  ON tutor_profiles(niveau COLLATE NOCASE);

CREATE TABLE slots (
    id       INTEGER PRIMARY KEY,
    tutor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    debut    TEXT NOT NULL,
    fin      TEXT NOT NULL,
    lieu     TEXT NOT NULL DEFAULT 'en ligne',
    statut   TEXT NOT NULL DEFAULT 'libre'
             CHECK (statut IN ('libre', 'reserve', 'annule')),
    CHECK (fin > debut),
    UNIQUE (tutor_id, debut)
);
CREATE INDEX idx_slots_tutor_debut ON slots(tutor_id, debut);
CREATE INDEX idx_slots_debut       ON slots(debut);

CREATE TABLE reservations (
    id        INTEGER PRIMARY KEY,
    slot_id   INTEGER NOT NULL REFERENCES slots(id) ON DELETE CASCADE,
    eleve_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    statut    TEXT NOT NULL DEFAULT 'confirmee'
              CHECK (statut IN ('confirmee', 'annulee')),
    cree_le   TEXT NOT NULL DEFAULT (datetime('now')),
    annule_le TEXT
);
-- Le cœur de la garantie anti-double-booking : au plus UNE réservation
-- confirmée par créneau, quoi qu'il arrive côté applicatif.
CREATE UNIQUE INDEX idx_reservation_confirmee_unique
    ON reservations(slot_id) WHERE statut = 'confirmee';
CREATE INDEX idx_reservations_eleve ON reservations(eleve_id, statut);

CREATE TABLE waitlist (
    id       INTEGER PRIMARY KEY,
    slot_id  INTEGER NOT NULL REFERENCES slots(id) ON DELETE CASCADE,
    eleve_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cree_le  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (slot_id, eleve_id)
);
CREATE INDEX idx_waitlist_slot ON waitlist(slot_id, cree_le);
"""

_MIGRATION_2 = """
-- Avis laissés par un élève après une séance (note de 1 à 5).
CREATE TABLE reviews (
    id             INTEGER PRIMARY KEY,
    reservation_id INTEGER NOT NULL UNIQUE REFERENCES reservations(id) ON DELETE CASCADE,
    eleve_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tutor_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    note           INTEGER NOT NULL CHECK (note BETWEEN 1 AND 5),
    commentaire    TEXT NOT NULL DEFAULT '',
    cree_le        TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX idx_reviews_tutor ON reviews(tutor_id);
"""

MIGRATIONS: dict[int, str] = {1: _MIGRATION_1, 2: _MIGRATION_2}


def migrate(conn: sqlite3.Connection) -> int:
    """Applique les migrations manquantes et renvoie la version finale."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    for target in sorted(MIGRATIONS):
        if target > version:
            # ``executescript`` committe implicitement toute transaction
            # ouverte avant de s'exécuter : BEGIN/COMMIT font donc partie
            # du script lui-même pour garder la migration atomique.
            # PRAGMA ne supporte pas les paramètres liés ; ``target`` vient
            # de notre propre dictionnaire, jamais de l'utilisateur.
            script = (
                "BEGIN IMMEDIATE;\n"
                + MIGRATIONS[target]
                + f"\nPRAGMA user_version = {int(target)};\nCOMMIT;"
            )
            try:
                conn.executescript(script)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            version = target
    return version


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    """Ouvre une connexion configurée et migre le schéma si nécessaire.

    Chaque requête HTTP ouvre sa propre connexion : c'est ce qui rend la
    concurrence réelle (plusieurs connexions SQLite sur le même fichier)
    et donc le test de double-booking concurrent significatif.
    """
    conn = sqlite3.connect(str(path), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        # WAL : lecteurs et écrivain se bloquent moins mutuellement.
        conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    return conn
