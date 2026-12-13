"""Tests HTTP de bout en bout : vrai serveur, vraies requêtes (urllib).

Le serveur tourne sur un port éphémère (0) avec une base temporaire ;
chaque test repart d'une base neuve via un nouveau serveur.
"""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from app.api import make_handler
from app.db import connect
from tests.helpers import future


class ApiClient:
    def __init__(self, base: str):
        self.base = base
        self.token = None

    def call(self, method: str, path: str, body: dict | None = None,
             token: str | None = None, raw: bool = False):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        bearer = token if token is not None else self.token
        if bearer:
            req.add_header("Authorization", f"Bearer {bearer}")
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                payload = res.read()
                return res.status, payload if raw else json.loads(payload or b"null"), res.headers
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            return exc.code, payload if raw else json.loads(payload or b"null"), exc.headers


class TestApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = str(Path(self.tmp.name) / "test.db")
        connect(db_path).close()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db_path))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.api = ApiClient(f"http://127.0.0.1:{self.server.server_address[1]}")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    # -- fabriques -------------------------------------------------------- #
    def register(self, email, role="eleve", nom="Utilisateur Test"):
        status, data, _ = self.api.call("POST", "/api/auth/inscription", {
            "email": email, "nom": nom, "password": "motdepasse-test", "role": role})
        self.assertEqual(status, 201, data)
        return data

    def tutor_with_slot(self):
        tutor = self.register("tuteur@exemple.fr", role="tuteur", nom="Tuteur Test")
        status, _, _ = self.api.call("PUT", "/api/profil-tuteur", {
            "matiere": "Mathématiques", "niveau": "3ème", "tarif_h": 20,
            "ville": "Paris"}, token=tutor["token"])
        self.assertEqual(status, 200)
        status, slot, _ = self.api.call("POST", "/api/creneaux", {
            "debut": future(days=7, hour=16), "fin": future(days=7, hour=17),
            "lieu": "Paris"}, token=tutor["token"])
        self.assertEqual(status, 201, slot)
        return tutor, slot

    # -- tests ------------------------------------------------------------ #
    def test_health_and_frontend_served(self):
        status, data, _ = self.api.call("GET", "/api/health")
        self.assertEqual((status, data["statut"]), (200, "ok"))
        status, html, headers = self.api.call("GET", "/", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"Tutorat", html)
        self.assertIn("text/html", headers["Content-Type"])
        status, js, _ = self.api.call("GET", "/static/app.js", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"/api/reservations", js)

    def test_path_traversal_blocked(self):
        status, _, _ = self.api.call("GET", "/static/../app/api.py", raw=True)
        self.assertIn(status, (400, 404))

    def test_full_booking_flow(self):
        tutor, slot = self.tutor_with_slot()
        # Recherche publique
        status, tutors, _ = self.api.call("GET", "/api/tuteurs?matiere=math")
        self.assertEqual(status, 200)
        self.assertEqual(len(tutors), 1)
        self.assertEqual(tutors[0]["creneaux_libres"], 1)
        status, slots, _ = self.api.call("GET", "/api/creneaux")
        self.assertEqual([s["id"] for s in slots], [slot["id"]])

        eleve = self.register("eleve@exemple.fr", nom="Élève Un")
        # Réservation sans token -> 401
        status, err, _ = self.api.call(
            "POST", "/api/reservations", {"slot_id": slot["id"]}, token="")
        self.assertEqual(status, 401)
        self.assertEqual(err["code"], "non_authentifie")
        # Réservation OK -> 201
        status, resa, _ = self.api.call(
            "POST", "/api/reservations", {"slot_id": slot["id"]}, token=eleve["token"])
        self.assertEqual(status, 201, resa)
        self.assertEqual(resa["statut"], "confirmee")
        # Double-booking par un autre élève -> 409
        autre = self.register("eleve2@exemple.fr", nom="Élève Deux")
        status, err, _ = self.api.call(
            "POST", "/api/reservations", {"slot_id": slot["id"]}, token=autre["token"])
        self.assertEqual(status, 409)
        self.assertEqual(err["code"], "conflit")
        # Liste d'attente puis annulation -> promotion
        status, wait, _ = self.api.call(
            "POST", f"/api/creneaux/{slot['id']}/liste-attente", {}, token=autre["token"])
        self.assertEqual((status, wait["position"]), (201, 1))
        status, cancelled, _ = self.api.call(
            "POST", f"/api/reservations/{resa['id']}/annuler", {}, token=eleve["token"])
        self.assertEqual(status, 200)
        self.assertEqual(cancelled["promu_depuis_liste_attente"]["eleve_nom"], "Élève Deux")
        # Mes réservations (côté promu) et export ICS
        status, mine, _ = self.api.call(
            "GET", "/api/mes-reservations", token=autre["token"])
        self.assertEqual(len(mine), 1)
        status, ics, headers = self.api.call(
            "GET", "/api/export.ics", token=autre["token"], raw=True)
        self.assertEqual(status, 200)
        self.assertIn("text/calendar", headers["Content-Type"])
        self.assertIn(b"BEGIN:VEVENT", ics)
        self.assertIn("Mathématiques".encode(), ics)

    def test_auth_errors_and_roles(self):
        status, err, _ = self.api.call("POST", "/api/auth/connexion", {
            "email": "inconnu@exemple.fr", "password": "motdepasse-test"})
        self.assertEqual(status, 401)
        eleve = self.register("eleve@exemple.fr")
        # Un élève ne peut pas publier de créneau -> 403
        status, err, _ = self.api.call("POST", "/api/creneaux", {
            "debut": future(hour=16), "fin": future(hour=17)}, token=eleve["token"])
        self.assertEqual((status, err["code"]), (403, "interdit"))
        # E-mail en double -> 409 ; mot de passe court -> 400
        status, _, _ = self.api.call("POST", "/api/auth/inscription", {
            "email": "eleve@exemple.fr", "nom": "Autre", "password": "motdepasse-test"})
        self.assertEqual(status, 409)
        status, err, _ = self.api.call("POST", "/api/auth/inscription", {
            "email": "x@exemple.fr", "nom": "X X", "password": "court"})
        self.assertEqual((status, err["code"]), (400, "validation"))
        # Déconnexion puis token invalide
        self.api.call("POST", "/api/auth/deconnexion", {}, token=eleve["token"])
        status, _, _ = self.api.call("GET", "/api/moi", token=eleve["token"])
        self.assertEqual(status, 401)

    def test_unknown_route_and_bad_json(self):
        status, err, _ = self.api.call("GET", "/api/nimporte-quoi")
        self.assertEqual(status, 401)  # auth exigée avant routage fin
        eleve = self.register("eleve@exemple.fr")
        status, err, _ = self.api.call(
            "GET", "/api/nimporte-quoi", token=eleve["token"])
        self.assertEqual((status, err["code"]), (404, "introuvable"))
        # JSON malformé -> 400 propre, pas un 500
        req = urllib.request.Request(
            self.api.base + "/api/auth/connexion", data=b"{pas du json",
            method="POST")
        req.add_header("Content-Type", "application/json")
        try:
            urllib.request.urlopen(req, timeout=10)
            self.fail("aurait dû lever HTTPError")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)

    def test_recurring_slots_endpoint(self):
        tutor = self.register("tuteur@exemple.fr", role="tuteur", nom="Tuteur Test")
        status, result, _ = self.api.call("POST", "/api/creneaux/recurrents", {
            "premier_debut": future(days=7, hour=16), "duree_minutes": 90,
            "semaines": 4, "lieu": "en ligne"}, token=tutor["token"])
        self.assertEqual(status, 201, result)
        self.assertEqual(len(result["crees"]), 4)
        self.assertEqual(result["ignores_conflit"], 0)


if __name__ == "__main__":
    unittest.main()
