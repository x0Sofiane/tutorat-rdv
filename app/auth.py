"""Authentification : hachage salé des mots de passe et sessions par token.

- Mots de passe : PBKDF2-HMAC-SHA256 (``hashlib.pbkdf2_hmac``), sel aléatoire
  de 16 octets par utilisateur, 210 000 itérations (recommandation OWASP
  pour PBKDF2-HMAC-SHA256). Format stocké, auto-descriptif :
  ``pbkdf2_sha256$<itérations>$<sel b64>$<empreinte b64>`` — le nombre
  d'itérations pourra être augmenté plus tard sans casser les anciens hashes.
- Sessions : token opaque de 32 octets aléatoires (``secrets``). Seule
  l'empreinte SHA-256 du token est stockée en base : une fuite de la base
  ne donne pas de tokens utilisables. Expiration après 7 jours.
- Comparaisons en temps constant (``hmac.compare_digest``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

ITERATIONS = 210_000
SESSION_DAYS = 7


def hash_password(password: str, iterations: int = ITERATIONS) -> str:
    """Renvoie l'empreinte salée d'un mot de passe, au format stocké."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(
        iterations,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    """Vérifie un mot de passe contre l'empreinte stockée (temps constant)."""
    try:
        algo, iterations, salt_b64, digest_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    """Crée une session et renvoie le token en clair (montré une seule fois)."""
    token = secrets.token_urlsafe(32)
    expire = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)
    conn.execute(
        "INSERT INTO sessions(token_hash, user_id, expire_le) VALUES (?,?,?)",
        (_token_hash(token), user_id, expire.strftime("%Y-%m-%d %H:%M:%S")),
    )
    return token


def user_for_token(conn: sqlite3.Connection, token: str | None) -> sqlite3.Row | None:
    """Renvoie l'utilisateur d'un token valide et non expiré, sinon ``None``."""
    if not token:
        return None
    row = conn.execute(
        """SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token_hash = ? AND s.expire_le > datetime('now')""",
        (_token_hash(token),),
    ).fetchone()
    return row


def delete_session(conn: sqlite3.Connection, token: str | None) -> None:
    """Révoque une session (déconnexion)."""
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
