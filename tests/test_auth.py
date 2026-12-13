"""Tests d'authentification : hachage, sessions, rôles, validation."""

import unittest

from app import auth, services
from app.db import connect
from app.errors import AuthError, ConflictError, ValidationError


class TestPasswordHashing(unittest.TestCase):
    def test_hash_format_and_verify(self):
        stored = auth.hash_password("motdepasse-solide")
        algo, iterations, salt, digest = stored.split("$")
        self.assertEqual(algo, "pbkdf2_sha256")
        self.assertGreaterEqual(int(iterations), 100_000)
        self.assertTrue(salt and digest)
        self.assertTrue(auth.verify_password("motdepasse-solide", stored))
        self.assertFalse(auth.verify_password("mauvais-mot-de-passe", stored))

    def test_same_password_different_salts(self):
        self.assertNotEqual(auth.hash_password("identique123"),
                            auth.hash_password("identique123"))

    def test_verify_rejects_garbage(self):
        self.assertFalse(auth.verify_password("x", "pas-un-hash"))
        self.assertFalse(auth.verify_password("x", "md5$1$aa$bb"))


class TestAccounts(unittest.TestCase):
    def setUp(self):
        self.conn = connect()

    def tearDown(self):
        self.conn.close()

    def test_register_and_login(self):
        result = services.register(
            self.conn, email="Eleve@Exemple.fr", nom="Élève Un",
            password="motdepasse1", role="eleve")
        self.assertEqual(result["utilisateur"]["email"], "eleve@exemple.fr")
        self.assertNotIn("password_hash", result["utilisateur"])
        logged = services.login(
            self.conn, email="eleve@exemple.fr", password="motdepasse1")
        self.assertEqual(logged["utilisateur"]["id"], result["utilisateur"]["id"])
        user = auth.user_for_token(self.conn, logged["token"])
        self.assertEqual(user["nom"], "Élève Un")

    def test_duplicate_email_rejected_case_insensitive(self):
        services.register(self.conn, email="a@exemple.fr", nom="A A",
                          password="motdepasse1")
        with self.assertRaises(ConflictError):
            services.register(self.conn, email="A@EXEMPLE.FR", nom="B B",
                              password="motdepasse2")

    def test_login_wrong_password_and_unknown_email_same_error(self):
        services.register(self.conn, email="a@exemple.fr", nom="A A",
                          password="motdepasse1")
        with self.assertRaises(AuthError):
            services.login(self.conn, email="a@exemple.fr", password="faux-faux")
        with self.assertRaises(AuthError):
            services.login(self.conn, email="inconnu@exemple.fr", password="motdepasse1")

    def test_validation(self):
        with self.assertRaises(ValidationError):  # e-mail invalide
            services.register(self.conn, email="pas-un-email", nom="A A",
                              password="motdepasse1")
        with self.assertRaises(ValidationError):  # mot de passe trop court
            services.register(self.conn, email="a@exemple.fr", nom="A A", password="court")
        with self.assertRaises(ValidationError):  # admin non auto-inscriptible
            services.register(self.conn, email="a@exemple.fr", nom="A A",
                              password="motdepasse1", role="admin")

    def test_session_revocation_and_expiry(self):
        result = services.register(self.conn, email="a@exemple.fr", nom="A A",
                                   password="motdepasse1")
        token = result["token"]
        self.assertIsNotNone(auth.user_for_token(self.conn, token))
        auth.delete_session(self.conn, token)
        self.assertIsNone(auth.user_for_token(self.conn, token))
        # Session expirée : rejetée même si le token est correct.
        token2 = auth.create_session(self.conn, result["utilisateur"]["id"])
        self.conn.execute("UPDATE sessions SET expire_le = datetime('now', '-1 day')")
        self.assertIsNone(auth.user_for_token(self.conn, token2))
        self.assertIsNone(auth.user_for_token(self.conn, None))
        self.assertIsNone(auth.user_for_token(self.conn, "token-bidon"))

    def test_token_not_stored_in_clear(self):
        result = services.register(self.conn, email="a@exemple.fr", nom="A A",
                                   password="motdepasse1")
        stored = self.conn.execute("SELECT token_hash FROM sessions").fetchone()[0]
        self.assertNotEqual(stored, result["token"])
        self.assertEqual(len(stored), 64)  # SHA-256 hexadécimal


if __name__ == "__main__":
    unittest.main()
