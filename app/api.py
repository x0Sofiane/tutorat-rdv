"""API JSON + service du frontend, en bibliothèque standard uniquement.

Serveur : ``http.server.ThreadingHTTPServer``. Chaque requête ouvre sa
propre connexion SQLite (voir :mod:`app.db`), ce qui rend la concurrence
réelle entre requêtes simultanées.

Routes (détail complet dans le README) :
    GET    /                              frontend
    GET    /api/health
    POST   /api/auth/inscription          {email, nom, password, role}
    POST   /api/auth/connexion            {email, password}
    POST   /api/auth/deconnexion          (Bearer)
    GET    /api/moi                       (Bearer)
    PUT    /api/profil-tuteur             (Bearer tuteur)
    GET    /api/tuteurs?matiere=&niveau=&ville=&q=&tarif_max=&disponible_avant=
    GET    /api/tuteurs/{id}
    GET    /api/creneaux?matiere=&niveau=&tutor_id=&apres=&avant=
    POST   /api/creneaux                  (Bearer tuteur) {debut, fin, lieu}
    POST   /api/creneaux/recurrents       (Bearer tuteur)
    DELETE /api/creneaux/{id}             (Bearer tuteur/admin)
    POST   /api/creneaux/{id}/liste-attente   (Bearer élève)
    DELETE /api/creneaux/{id}/liste-attente   (Bearer élève)
    POST   /api/reservations              (Bearer élève) {slot_id}
    POST   /api/reservations/{id}/annuler (Bearer)
    POST   /api/reservations/{id}/avis    (Bearer élève) {note, commentaire}
    GET    /api/mes-reservations          (Bearer)
    GET    /api/export.ics                (Bearer) calendrier iCalendar
    GET    /api/admin/stats               (Bearer admin)

Erreurs : ``{"erreur": "<message>", "code": "<code stable>"}`` avec le code
HTTP correspondant (400 validation, 401 non authentifié, 403 interdit,
404 introuvable, 409 conflit — dont le double-booking).
"""

from __future__ import annotations

import json
import mimetypes
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import auth, services
from .db import connect
from .errors import AuthError, DomainError, NotFoundError, ValidationError
from .ics import reservations_to_ics

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
MAX_BODY = 64 * 1024  # 64 Kio : largement assez pour nos payloads JSON


def make_handler(db_path: str):
    """Fabrique un handler lié à un fichier de base de données."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "TutoratRDV/1.0"

        # -- utilitaires -------------------------------------------------- #
        def log_message(self, fmt, *args):  # journal concis sur stderr
            import sys
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

        def _send(self, status: int, body: bytes, content_type: str,
                  extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload):
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _error(self, exc: DomainError):
            self._json(exc.status, {"erreur": exc.message, "code": exc.code})

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ValidationError("Corps de requête trop volumineux.")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise ValidationError("JSON invalide.") from None
            if not isinstance(data, dict):
                raise ValidationError("Le corps doit être un objet JSON.")
            return data

        def _token(self) -> str | None:
            header = self.headers.get("Authorization") or ""
            return header[7:] if header.startswith("Bearer ") else None

        def _require_user(self, conn):
            user = auth.user_for_token(conn, self._token())
            if user is None:
                raise AuthError("Connexion requise (en-tête Authorization: Bearer <token>).")
            return user

        def _static(self, name: str):
            # Protection anti path-traversal : le fichier doit rester dans static/
            path = (STATIC_DIR / name).resolve()
            if STATIC_DIR.resolve() not in path.parents or not path.is_file():
                raise NotFoundError("Fichier introuvable.")
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if content_type.startswith("text/") or "javascript" in content_type:
                content_type += "; charset=utf-8"
            self._send(200, path.read_bytes(), content_type)

        # -- routage ------------------------------------------------------ #
        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PUT(self):
            self._dispatch("PUT")

        def do_DELETE(self):
            self._dispatch("DELETE")

        def _dispatch(self, method: str):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            conn = connect(db_path)
            try:
                self._route(method, path, query, conn)
            except DomainError as exc:
                self._error(exc)
            except Exception:  # ne jamais fuiter de trace au client
                import traceback
                traceback.print_exc()
                self._json(500, {"erreur": "Erreur interne.", "code": "interne"})
            finally:
                conn.close()

        def _route(self, method, path, query, conn):
            # Frontend
            if method == "GET" and path == "/":
                return self._static("index.html")
            if method == "GET" and path.startswith("/static/"):
                return self._static(path[len("/static/"):])

            # Santé / public
            if method == "GET" and path == "/api/health":
                return self._json(200, {"statut": "ok", "service": "tutorat-rdv"})
            if method == "GET" and path == "/api/tuteurs":
                return self._json(200, services.search_tutors(
                    conn, matiere=query.get("matiere"), niveau=query.get("niveau"),
                    ville=query.get("ville"), q=query.get("q"),
                    tarif_max=query.get("tarif_max"),
                    disponible_avant=query.get("disponible_avant")))
            m = re.fullmatch(r"/api/tuteurs/(\d+)", path)
            if method == "GET" and m:
                return self._json(200, services.get_tutor(conn, int(m.group(1))))
            if method == "GET" and path == "/api/creneaux":
                tutor_id = query.get("tutor_id")
                return self._json(200, services.list_slots(
                    conn, matiere=query.get("matiere"), niveau=query.get("niveau"),
                    tutor_id=int(tutor_id) if tutor_id and tutor_id.isdigit() else None,
                    apres=query.get("apres"), avant=query.get("avant")))

            # Authentification
            if method == "POST" and path == "/api/auth/inscription":
                d = self._body()
                return self._json(201, services.register(
                    conn, email=d.get("email", ""), nom=d.get("nom", ""),
                    password=d.get("password", ""), role=d.get("role", "eleve")))
            if method == "POST" and path == "/api/auth/connexion":
                d = self._body()
                return self._json(200, services.login(
                    conn, email=d.get("email", ""), password=d.get("password", "")))
            if method == "POST" and path == "/api/auth/deconnexion":
                auth.delete_session(conn, self._token())
                return self._json(200, {"message": "Déconnecté."})

            # Tout le reste exige une session valide.
            user = self._require_user(conn)

            if method == "GET" and path == "/api/moi":
                return self._json(200, services.public_user(user))
            if method == "PUT" and path == "/api/profil-tuteur":
                d = self._body()
                return self._json(200, services.upsert_tutor_profile(
                    conn, user, matiere=d.get("matiere", ""), niveau=d.get("niveau", ""),
                    tarif_h=d.get("tarif_h"), ville=d.get("ville", ""),
                    bio=d.get("bio", "")))
            if method == "POST" and path == "/api/creneaux":
                d = self._body()
                return self._json(201, services.create_slot(
                    conn, user, debut=d.get("debut", ""), fin=d.get("fin", ""),
                    lieu=d.get("lieu", "en ligne")))
            if method == "POST" and path == "/api/creneaux/recurrents":
                d = self._body()
                return self._json(201, services.generate_recurring_slots(
                    conn, user, premier_debut=d.get("premier_debut", ""),
                    duree_minutes=d.get("duree_minutes"), semaines=d.get("semaines"),
                    lieu=d.get("lieu", "en ligne")))
            m = re.fullmatch(r"/api/creneaux/(\d+)", path)
            if method == "DELETE" and m:
                services.delete_slot(conn, user, int(m.group(1)))
                return self._json(200, {"message": "Créneau retiré."})
            m = re.fullmatch(r"/api/creneaux/(\d+)/liste-attente", path)
            if method == "POST" and m:
                return self._json(201, services.join_waitlist(conn, user, int(m.group(1))))
            if method == "DELETE" and m:
                services.leave_waitlist(conn, user, int(m.group(1)))
                return self._json(200, {"message": "Retiré de la liste d'attente."})
            if method == "POST" and path == "/api/reservations":
                d = self._body()
                slot_id = d.get("slot_id")
                if not isinstance(slot_id, int):
                    raise ValidationError("slot_id (entier) requis.")
                return self._json(201, services.book_slot(conn, user, slot_id))
            m = re.fullmatch(r"/api/reservations/(\d+)/annuler", path)
            if method == "POST" and m:
                return self._json(200, services.cancel_reservation(conn, user, int(m.group(1))))
            m = re.fullmatch(r"/api/reservations/(\d+)/avis", path)
            if method == "POST" and m:
                d = self._body()
                return self._json(201, services.add_review(
                    conn, user, int(m.group(1)), note=d.get("note"),
                    commentaire=d.get("commentaire", "")))
            if method == "GET" and path == "/api/mes-reservations":
                return self._json(200, services.my_reservations(conn, user))
            if method == "GET" and path == "/api/export.ics":
                confirmed = [r for r in services.my_reservations(conn, user)
                             if r["statut"] == "confirmee"]
                body = reservations_to_ics(confirmed).encode("utf-8")
                return self._send(200, body, "text/calendar; charset=utf-8",
                                  {"Content-Disposition":
                                   'attachment; filename="tutorat-rdv.ics"'})
            if method == "GET" and path == "/api/admin/stats":
                return self._json(200, services.admin_stats(conn, user))

            raise NotFoundError(f"Route inconnue : {method} {path}")

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8000, db_path: str = "tutorat.db"):
    """Lance le serveur (bloquant). Crée/migre la base au démarrage."""
    connect(db_path).close()
    server = ThreadingHTTPServer((host, port), make_handler(db_path))
    print(f"Tutorat RDV — http://{host}:{port}  (base : {db_path})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt.")
