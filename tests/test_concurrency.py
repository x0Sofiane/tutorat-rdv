"""Double-booking concurrent simulé : N élèves, 1 créneau, 1 seul gagnant.

Chaque thread ouvre sa propre connexion SQLite sur le même fichier (comme le
font les requêtes HTTP simultanées) et tous partent en même temps grâce à
une ``threading.Barrier``. On vérifie : exactement une réservation confirmée,
N-1 conflits propres (pas d'erreur SQLite brute), créneau marqué réservé.
"""

import tempfile
import threading
import unittest
from pathlib import Path

from app import services
from app.db import connect
from app.errors import ConflictError
from tests.helpers import make_slot, make_tutor, make_user

THREADS = 8


class TestConcurrentBooking(unittest.TestCase):
    def test_only_one_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "concurrence.db")
            setup = connect(db_path)
            tutor = make_tutor(setup)
            slot = make_slot(setup, tutor)
            eleves = [make_user(setup, nom=f"Élève {i}") for i in range(THREADS)]
            setup.close()

            barrier = threading.Barrier(THREADS)
            results: list[str] = []
            lock = threading.Lock()

            def attempt(eleve_id: int):
                conn = connect(db_path)
                try:
                    user = conn.execute(
                        "SELECT * FROM users WHERE id = ?", (eleve_id,)).fetchone()
                    barrier.wait(timeout=10)  # départ simultané
                    services.book_slot(conn, user, slot["id"])
                    outcome = "ok"
                except ConflictError:
                    outcome = "conflit"
                except Exception as exc:  # toute autre erreur = échec du test
                    outcome = f"erreur:{type(exc).__name__}:{exc}"
                finally:
                    conn.close()
                with lock:
                    results.append(outcome)

            threads = [threading.Thread(target=attempt, args=(e["id"],))
                       for e in eleves]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)

            self.assertEqual(results.count("ok"), 1, results)
            self.assertEqual(results.count("conflit"), THREADS - 1, results)

            check = connect(db_path)
            confirmed = check.execute(
                "SELECT COUNT(*) FROM reservations WHERE statut='confirmee'"
            ).fetchone()[0]
            self.assertEqual(confirmed, 1)
            statut = check.execute(
                "SELECT statut FROM slots WHERE id = ?", (slot["id"],)).fetchone()[0]
            self.assertEqual(statut, "reserve")
            check.close()


if __name__ == "__main__":
    unittest.main()
