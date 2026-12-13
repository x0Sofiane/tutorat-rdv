"""Règles métier de Tutorat RDV.

Ce module ne connaît ni HTTP ni JSON : il reçoit une connexion SQLite et des
valeurs Python, et lève des erreurs de :mod:`app.errors`. L'API
(:mod:`app.api`) n'est qu'une couche de traduction.

Garantie centrale — pas de double-booking :
``book_slot`` ouvre une transaction ``BEGIN IMMEDIATE`` (verrou d'écriture
SQLite pris dès le départ, donc les réservations concurrentes se sérialisent),
vérifie l'état du créneau, insère la réservation, puis commit. En dernier
recours, l'index unique partiel sur ``reservations(slot_id)
WHERE statut='confirmee'`` fait échouer toute insertion en double, même si
le code applicatif avait un bug. Le test de concurrence
(``tests/test_concurrency.py``) lance 8 réservations simultanées sur le même
créneau, via 8 connexions distinctes, et vérifie qu'une seule réussit.

Convention de dates : ISO 8601 naïf (``2027-01-15T16:00:00``), interprété
en UTC. C'est une limite assumée et documentée dans le README.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone

from . import auth
from .errors import ConflictError, ForbiddenError, NotFoundError, ValidationError

ROLES = ("eleve", "tuteur", "admin")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# --------------------------------------------------------------------------- #
# Validation / utilitaires
# --------------------------------------------------------------------------- #

def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_dt(value: str, champ: str = "date") -> datetime:
    """Parse une date ISO 8601 ; lève ``ValidationError`` si elle est invalide."""
    if not isinstance(value, str):
        raise ValidationError(f"Le champ « {champ} » doit être une date ISO 8601.")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError(f"Date invalide pour « {champ} » : {value!r}") from None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _require_text(value, champ: str, min_len: int = 2, max_len: int = 500) -> str:
    if not isinstance(value, str) or len(value.strip()) < min_len:
        raise ValidationError(f"Le champ « {champ} » est requis ({min_len} caractères min.).")
    if len(value) > max_len:
        raise ValidationError(f"Le champ « {champ} » est trop long ({max_len} max.).")
    return value.strip()


def public_user(row: sqlite3.Row) -> dict:
    """Vue publique d'un utilisateur (jamais le hash du mot de passe)."""
    return {"id": row["id"], "email": row["email"], "nom": row["nom"], "role": row["role"]}


def _get_user(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise NotFoundError("Utilisateur introuvable.")
    return row


# --------------------------------------------------------------------------- #
# Comptes et authentification
# --------------------------------------------------------------------------- #

def register(conn, *, email: str, nom: str, password: str, role: str = "eleve") -> dict:
    """Crée un compte et renvoie l'utilisateur + un token de session.

    Le rôle ``admin`` ne peut pas être obtenu par l'inscription publique :
    un administrateur se crée hors ligne (voir README).
    """
    email = _require_text(email, "email", min_len=3, max_len=254).lower()
    if not _EMAIL_RE.match(email):
        raise ValidationError("Adresse e-mail invalide.")
    nom = _require_text(nom, "nom", max_len=120)
    if not isinstance(password, str) or len(password) < 8:
        raise ValidationError("Le mot de passe doit contenir au moins 8 caractères.")
    if role not in ("eleve", "tuteur"):
        raise ValidationError("Rôle invalide : « eleve » ou « tuteur ».")
    try:
        cur = conn.execute(
            "INSERT INTO users(email, nom, password_hash, role) VALUES (?,?,?,?)",
            (email, nom, auth.hash_password(password), role),
        )
    except sqlite3.IntegrityError:
        raise ConflictError("Un compte existe déjà avec cette adresse e-mail.") from None
    user = _get_user(conn, cur.lastrowid)
    return {"utilisateur": public_user(user), "token": auth.create_session(conn, user["id"])}


def login(conn, *, email: str, password: str) -> dict:
    """Vérifie les identifiants et ouvre une session.

    Le message d'erreur est identique que l'e-mail existe ou non, pour ne pas
    révéler quels comptes sont inscrits.
    """
    if not isinstance(email, str) or not isinstance(password, str):
        raise ValidationError("E-mail et mot de passe requis.")
    row = conn.execute(
        "SELECT * FROM users WHERE email = ? COLLATE NOCASE", (email.strip(),)
    ).fetchone()
    if row is None or not auth.verify_password(password, row["password_hash"]):
        from .errors import AuthError

        raise AuthError("E-mail ou mot de passe incorrect.")
    return {"utilisateur": public_user(row), "token": auth.create_session(conn, row["id"])}


# --------------------------------------------------------------------------- #
# Profils tuteurs et recherche
# --------------------------------------------------------------------------- #

def upsert_tutor_profile(conn, user: sqlite3.Row, *, matiere, niveau, tarif_h,
                         ville: str = "", bio: str = "") -> dict:
    """Crée ou met à jour le profil public d'un tuteur."""
    if user["role"] != "tuteur":
        raise ForbiddenError("Seul un compte tuteur peut publier un profil.")
    matiere = _require_text(matiere, "matiere", max_len=80)
    niveau = _require_text(niveau, "niveau", max_len=80)
    try:
        tarif = float(tarif_h)
    except (TypeError, ValueError):
        raise ValidationError("Le tarif horaire doit être un nombre.") from None
    if not (0 <= tarif <= 500):
        raise ValidationError("Le tarif horaire doit être entre 0 et 500 €.")
    conn.execute(
        """INSERT INTO tutor_profiles(user_id, matiere, niveau, tarif_h, ville, bio)
           VALUES (?,?,?,?,?,?)
           ON CONFLICT(user_id) DO UPDATE SET
             matiere=excluded.matiere, niveau=excluded.niveau,
             tarif_h=excluded.tarif_h, ville=excluded.ville, bio=excluded.bio""",
        (user["id"], matiere, niveau, tarif,
         _require_text(ville or " ", "ville", min_len=0, max_len=120) if ville else "",
         (bio or "")[:1000]),
    )
    return get_tutor(conn, user["id"])


def get_tutor(conn, tutor_id: int) -> dict:
    row = conn.execute(
        """SELECT u.id, u.nom, p.matiere, p.niveau, p.tarif_h, p.ville, p.bio,
                  (SELECT ROUND(AVG(note), 2) FROM reviews WHERE tutor_id = u.id) AS note_moyenne,
                  (SELECT COUNT(*) FROM reviews WHERE tutor_id = u.id) AS nb_avis
           FROM users u JOIN tutor_profiles p ON p.user_id = u.id
           WHERE u.id = ? AND u.role = 'tuteur'""",
        (tutor_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError("Tuteur introuvable (ou profil non publié).")
    return dict(row)


def search_tutors(conn, *, matiere=None, niveau=None, ville=None, q=None,
                  tarif_max=None, disponible_avant=None) -> list[dict]:
    """Recherche de tuteurs avec filtres combinables (tous optionnels).

    ``disponible_avant`` (date ISO) ne garde que les tuteurs ayant au moins
    un créneau libre commençant avant cette date.
    """
    sql = """SELECT u.id, u.nom, p.matiere, p.niveau, p.tarif_h, p.ville, p.bio,
                    (SELECT ROUND(AVG(note), 2) FROM reviews WHERE tutor_id = u.id) AS note_moyenne,
                    (SELECT COUNT(*) FROM reviews WHERE tutor_id = u.id) AS nb_avis,
                    (SELECT COUNT(*) FROM slots s
                      WHERE s.tutor_id = u.id AND s.statut = 'libre' AND s.debut > ?)
                      AS creneaux_libres
             FROM users u JOIN tutor_profiles p ON p.user_id = u.id
             WHERE u.role = 'tuteur'"""
    params: list = [_iso(_now())]
    if matiere:
        sql += " AND p.matiere LIKE ? COLLATE NOCASE"
        params.append(f"%{matiere}%")
    if niveau:
        sql += " AND p.niveau LIKE ? COLLATE NOCASE"
        params.append(f"%{niveau}%")
    if ville:
        sql += " AND p.ville LIKE ? COLLATE NOCASE"
        params.append(f"%{ville}%")
    if q:
        sql += " AND (u.nom LIKE ? COLLATE NOCASE OR p.bio LIKE ? COLLATE NOCASE)"
        params += [f"%{q}%", f"%{q}%"]
    if tarif_max is not None:
        try:
            params.append(float(tarif_max))
        except (TypeError, ValueError):
            raise ValidationError("tarif_max doit être un nombre.") from None
        sql += " AND p.tarif_h <= ?"
    if disponible_avant:
        avant = _iso(parse_dt(disponible_avant, "disponible_avant"))
        sql += """ AND EXISTS (SELECT 1 FROM slots s WHERE s.tutor_id = u.id
                               AND s.statut = 'libre' AND s.debut > ? AND s.debut < ?)"""
        params += [_iso(_now()), avant]
    sql += " ORDER BY note_moyenne DESC NULLS LAST, p.tarif_h ASC, u.nom ASC"
    return [dict(r) for r in conn.execute(sql, params)]


# --------------------------------------------------------------------------- #
# Créneaux
# --------------------------------------------------------------------------- #

def _check_slot_conflict(conn, tutor_id: int, debut: datetime, fin: datetime) -> None:
    clash = conn.execute(
        """SELECT 1 FROM slots WHERE tutor_id = ? AND statut != 'annule'
           AND debut < ? AND fin > ?""",
        (tutor_id, _iso(fin), _iso(debut)),
    ).fetchone()
    if clash:
        raise ConflictError("Ce créneau chevauche un créneau existant du tuteur.")


def create_slot(conn, user: sqlite3.Row, *, debut: str, fin: str,
                lieu: str = "en ligne") -> dict:
    """Publie un créneau. Refuse le passé, les durées absurdes et les conflits."""
    if user["role"] != "tuteur":
        raise ForbiddenError("Seul un tuteur peut publier des créneaux.")
    debut_dt, fin_dt = parse_dt(debut, "debut"), parse_dt(fin, "fin")
    if fin_dt <= debut_dt:
        raise ValidationError("La fin doit être après le début.")
    if fin_dt - debut_dt > timedelta(hours=8):
        raise ValidationError("Un créneau ne peut pas durer plus de 8 heures.")
    if debut_dt <= _now():
        raise ValidationError("Le créneau doit commencer dans le futur.")
    lieu = _require_text(lieu or "en ligne", "lieu", max_len=200)
    conn.execute("BEGIN IMMEDIATE")
    try:
        _check_slot_conflict(conn, user["id"], debut_dt, fin_dt)
        cur = conn.execute(
            "INSERT INTO slots(tutor_id, debut, fin, lieu) VALUES (?,?,?,?)",
            (user["id"], _iso(debut_dt), _iso(fin_dt), lieu),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get_slot(conn, cur.lastrowid)


def generate_recurring_slots(conn, user: sqlite3.Row, *, premier_debut: str,
                             duree_minutes: int, semaines: int,
                             lieu: str = "en ligne") -> dict:
    """Génère un créneau hebdomadaire répété ``semaines`` fois.

    Les occurrences en conflit avec un créneau existant sont ignorées et
    comptées, plutôt que de faire échouer toute la série.
    """
    if user["role"] != "tuteur":
        raise ForbiddenError("Seul un tuteur peut publier des créneaux.")
    try:
        duree, semaines = int(duree_minutes), int(semaines)
    except (TypeError, ValueError):
        raise ValidationError("duree_minutes et semaines doivent être des entiers.") from None
    if not (15 <= duree <= 480):
        raise ValidationError("La durée doit être entre 15 et 480 minutes.")
    if not (1 <= semaines <= 52):
        raise ValidationError("Le nombre de semaines doit être entre 1 et 52.")
    start = parse_dt(premier_debut, "premier_debut")
    created, skipped = [], 0
    for week in range(semaines):
        debut = start + timedelta(weeks=week)
        try:
            created.append(create_slot(
                conn, user, debut=_iso(debut),
                fin=_iso(debut + timedelta(minutes=duree)), lieu=lieu))
        except ConflictError:
            skipped += 1
    return {"crees": created, "ignores_conflit": skipped}


def get_slot(conn, slot_id: int) -> dict:
    row = conn.execute(
        """SELECT s.id, s.tutor_id, t.nom AS tuteur_nom, p.matiere, p.niveau,
                  p.tarif_h, s.debut, s.fin, s.lieu, s.statut
           FROM slots s JOIN users t ON t.id = s.tutor_id
           LEFT JOIN tutor_profiles p ON p.user_id = s.tutor_id
           WHERE s.id = ?""",
        (slot_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError("Créneau introuvable.")
    return dict(row)


def list_slots(conn, *, matiere=None, niveau=None, tutor_id=None,
               apres=None, avant=None, libres_uniquement: bool = True) -> list[dict]:
    """Liste les créneaux (libres et futurs par défaut), filtrables."""
    sql = """SELECT s.id, s.tutor_id, t.nom AS tuteur_nom, p.matiere, p.niveau,
                    p.tarif_h, s.debut, s.fin, s.lieu, s.statut
             FROM slots s JOIN users t ON t.id = s.tutor_id
             LEFT JOIN tutor_profiles p ON p.user_id = s.tutor_id
             WHERE s.debut > ?"""
    params: list = [_iso(parse_dt(apres, "apres")) if apres else _iso(_now())]
    if libres_uniquement:
        sql += " AND s.statut = 'libre'"
    else:
        sql += " AND s.statut != 'annule'"
    if matiere:
        sql += " AND p.matiere LIKE ? COLLATE NOCASE"
        params.append(f"%{matiere}%")
    if niveau:
        sql += " AND p.niveau LIKE ? COLLATE NOCASE"
        params.append(f"%{niveau}%")
    if tutor_id is not None:
        sql += " AND s.tutor_id = ?"
        params.append(int(tutor_id))
    if avant:
        sql += " AND s.debut < ?"
        params.append(_iso(parse_dt(avant, "avant")))
    sql += " ORDER BY s.debut ASC LIMIT 500"
    return [dict(r) for r in conn.execute(sql, params)]


def delete_slot(conn, user: sqlite3.Row, slot_id: int) -> None:
    """Retire un créneau libre (son tuteur ou un admin)."""
    slot = get_slot(conn, slot_id)
    if user["role"] != "admin" and slot["tutor_id"] != user["id"]:
        raise ForbiddenError("Vous ne pouvez retirer que vos propres créneaux.")
    if slot["statut"] == "reserve":
        raise ConflictError("Créneau réservé : annulez d'abord la réservation.")
    conn.execute("UPDATE slots SET statut = 'annule' WHERE id = ?", (slot_id,))


# --------------------------------------------------------------------------- #
# Réservations et liste d'attente
# --------------------------------------------------------------------------- #

def book_slot(conn, user: sqlite3.Row, slot_id: int) -> dict:
    """Réserve un créneau, sans double-booking possible (voir en-tête)."""
    if user["role"] != "eleve":
        raise ForbiddenError("Seul un compte élève peut réserver un créneau.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        slot = conn.execute("SELECT * FROM slots WHERE id = ?", (slot_id,)).fetchone()
        if slot is None:
            raise NotFoundError("Créneau introuvable.")
        if slot["tutor_id"] == user["id"]:
            raise ForbiddenError("Vous ne pouvez pas réserver votre propre créneau.")
        if parse_dt(slot["debut"]) <= _now():
            raise ValidationError("Ce créneau est déjà passé.")
        if slot["statut"] != "libre":
            raise ConflictError("Créneau déjà réservé. Rejoignez la liste d'attente.")
        cur = conn.execute(
            "INSERT INTO reservations(slot_id, eleve_id) VALUES (?,?)",
            (slot_id, user["id"]),
        )
        conn.execute("UPDATE slots SET statut = 'reserve' WHERE id = ?", (slot_id,))
        conn.execute("COMMIT")
        reservation_id = cur.lastrowid
    except sqlite3.IntegrityError:
        conn.execute("ROLLBACK")
        raise ConflictError("Créneau déjà réservé. Rejoignez la liste d'attente.") from None
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return get_reservation(conn, reservation_id)


def get_reservation(conn, reservation_id: int) -> dict:
    row = conn.execute(
        """SELECT r.id, r.slot_id, r.eleve_id, e.nom AS eleve_nom,
                  s.tutor_id, t.nom AS tuteur_nom, p.matiere, p.niveau,
                  s.debut, s.fin, s.lieu, r.statut, r.cree_le
           FROM reservations r
           JOIN slots s ON s.id = r.slot_id
           JOIN users e ON e.id = r.eleve_id
           JOIN users t ON t.id = s.tutor_id
           LEFT JOIN tutor_profiles p ON p.user_id = s.tutor_id
           WHERE r.id = ?""",
        (reservation_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError("Réservation introuvable.")
    return dict(row)


def cancel_reservation(conn, user: sqlite3.Row, reservation_id: int) -> dict:
    """Annule une réservation et promeut le premier de la liste d'attente.

    Autorisé à l'élève concerné, au tuteur de la séance et aux admins.
    La promotion est atomique : dans la même transaction, le premier élève
    en attente (ordre d'arrivée) obtient le créneau.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        resa = conn.execute(
            """SELECT r.*, s.tutor_id FROM reservations r
               JOIN slots s ON s.id = r.slot_id WHERE r.id = ?""",
            (reservation_id,),
        ).fetchone()
        if resa is None:
            raise NotFoundError("Réservation introuvable.")
        if user["role"] != "admin" and user["id"] not in (resa["eleve_id"], resa["tutor_id"]):
            raise ForbiddenError("Vous ne pouvez annuler que vos propres réservations.")
        if resa["statut"] != "confirmee":
            raise ConflictError("Cette réservation est déjà annulée.")
        conn.execute(
            "UPDATE reservations SET statut='annulee', annule_le=datetime('now') WHERE id=?",
            (reservation_id,),
        )
        promoted = None
        waiter = conn.execute(
            "SELECT * FROM waitlist WHERE slot_id = ? ORDER BY cree_le, id LIMIT 1",
            (resa["slot_id"],),
        ).fetchone()
        if waiter is not None:
            cur = conn.execute(
                "INSERT INTO reservations(slot_id, eleve_id) VALUES (?,?)",
                (resa["slot_id"], waiter["eleve_id"]),
            )
            conn.execute("DELETE FROM waitlist WHERE id = ?", (waiter["id"],))
            promoted = cur.lastrowid
        else:
            conn.execute(
                "UPDATE slots SET statut='libre' WHERE id = ?", (resa["slot_id"],))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    result = get_reservation(conn, reservation_id)
    result["promu_depuis_liste_attente"] = (
        get_reservation(conn, promoted) if promoted else None
    )
    return result


def join_waitlist(conn, user: sqlite3.Row, slot_id: int) -> dict:
    """Rejoint la liste d'attente d'un créneau déjà réservé."""
    if user["role"] != "eleve":
        raise ForbiddenError("Seul un compte élève peut rejoindre une liste d'attente.")
    slot = get_slot(conn, slot_id)
    if slot["statut"] == "libre":
        raise ValidationError("Ce créneau est libre : réservez-le directement.")
    if slot["statut"] == "annule":
        raise ConflictError("Ce créneau a été annulé.")
    try:
        conn.execute(
            "INSERT INTO waitlist(slot_id, eleve_id) VALUES (?,?)", (slot_id, user["id"]))
    except sqlite3.IntegrityError:
        raise ConflictError("Vous êtes déjà sur la liste d'attente de ce créneau.") from None
    position = conn.execute(
        "SELECT COUNT(*) FROM waitlist WHERE slot_id = ?", (slot_id,)).fetchone()[0]
    return {"slot_id": slot_id, "position": position}


def leave_waitlist(conn, user: sqlite3.Row, slot_id: int) -> None:
    cur = conn.execute(
        "DELETE FROM waitlist WHERE slot_id = ? AND eleve_id = ?", (slot_id, user["id"]))
    if cur.rowcount == 0:
        raise NotFoundError("Vous n'êtes pas sur la liste d'attente de ce créneau.")


def my_reservations(conn, user: sqlite3.Row) -> list[dict]:
    """Réservations de l'utilisateur : comme élève, ou comme tuteur (agenda)."""
    if user["role"] == "tuteur":
        where, param = "s.tutor_id = ?", user["id"]
    else:
        where, param = "r.eleve_id = ?", user["id"]
    rows = conn.execute(
        f"""SELECT r.id, r.slot_id, r.eleve_id, e.nom AS eleve_nom,
                   s.tutor_id, t.nom AS tuteur_nom, p.matiere, p.niveau,
                   s.debut, s.fin, s.lieu, r.statut, r.cree_le
            FROM reservations r
            JOIN slots s ON s.id = r.slot_id
            JOIN users e ON e.id = r.eleve_id
            JOIN users t ON t.id = s.tutor_id
            LEFT JOIN tutor_profiles p ON p.user_id = s.tutor_id
            WHERE {where} ORDER BY s.debut ASC""",
        (param,),
    )
    return [dict(r) for r in rows]


def add_review(conn, user: sqlite3.Row, reservation_id: int, *,
               note: int, commentaire: str = "") -> dict:
    """Avis de l'élève après une séance terminée (une fois par réservation)."""
    resa = get_reservation(conn, reservation_id)
    if resa["eleve_id"] != user["id"]:
        raise ForbiddenError("Seul l'élève de la séance peut laisser un avis.")
    if resa["statut"] != "confirmee":
        raise ConflictError("Impossible de noter une réservation annulée.")
    if parse_dt(resa["fin"]) > _now():
        raise ValidationError("La séance n'est pas encore terminée.")
    try:
        note = int(note)
    except (TypeError, ValueError):
        raise ValidationError("La note doit être un entier de 1 à 5.") from None
    if not (1 <= note <= 5):
        raise ValidationError("La note doit être entre 1 et 5.")
    try:
        cur = conn.execute(
            """INSERT INTO reviews(reservation_id, eleve_id, tutor_id, note, commentaire)
               VALUES (?,?,?,?,?)""",
            (reservation_id, user["id"], resa["tutor_id"], note, (commentaire or "")[:1000]),
        )
    except sqlite3.IntegrityError:
        raise ConflictError("Un avis existe déjà pour cette séance.") from None
    row = conn.execute("SELECT * FROM reviews WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def admin_stats(conn, user: sqlite3.Row) -> dict:
    if user["role"] != "admin":
        raise ForbiddenError("Réservé aux administrateurs.")
    def count(sql: str) -> int:
        return conn.execute(sql).fetchone()[0]

    return {
        "utilisateurs": count("SELECT COUNT(*) FROM users"),
        "tuteurs": count("SELECT COUNT(*) FROM users WHERE role='tuteur'"),
        "eleves": count("SELECT COUNT(*) FROM users WHERE role='eleve'"),
        "creneaux_libres": count("SELECT COUNT(*) FROM slots WHERE statut='libre'"),
        "reservations_confirmees": count(
            "SELECT COUNT(*) FROM reservations WHERE statut='confirmee'"),
        "en_liste_attente": count("SELECT COUNT(*) FROM waitlist"),
    }
