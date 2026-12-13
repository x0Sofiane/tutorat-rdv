"""Tests métier : créneaux, conflits, réservation, annulation, recherche."""

import sqlite3
import unittest

from app import services
from app.db import connect
from app.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from tests.helpers import future, make_slot, make_tutor, make_user


class Base(unittest.TestCase):
    def setUp(self):
        self.conn = connect()
        self.tutor = make_tutor(self.conn)
        self.eleve = make_user(self.conn, role="eleve", nom="Élève Un")

    def tearDown(self):
        self.conn.close()


class TestSlots(Base):
    def test_create_and_list(self):
        slot = make_slot(self.conn, self.tutor)
        self.assertEqual(slot["statut"], "libre")
        libres = services.list_slots(self.conn, matiere="math")  # insensible à la casse
        self.assertEqual([s["id"] for s in libres], [slot["id"]])

    def test_overlap_conflict(self):
        make_slot(self.conn, self.tutor, hour=16, duration_h=2)  # 16h–18h
        with self.assertRaises(ConflictError):  # 17h–18h chevauche
            make_slot(self.conn, self.tutor, hour=17)
        # Adjacent (18h–19h) : autorisé.
        make_slot(self.conn, self.tutor, hour=18)

    def test_other_tutor_same_time_ok(self):
        make_slot(self.conn, self.tutor, hour=16)
        other = make_tutor(self.conn, nom="Autre Tuteur")
        make_slot(self.conn, other, hour=16)  # pas de conflit entre tuteurs

    def test_invalid_slots(self):
        with self.assertRaises(ValidationError):  # fin avant début
            services.create_slot(self.conn, self.tutor,
                                 debut=future(hour=17), fin=future(hour=16))
        with self.assertRaises(ValidationError):  # dans le passé
            services.create_slot(self.conn, self.tutor,
                                 debut="2020-01-01T10:00:00", fin="2020-01-01T11:00:00")
        with self.assertRaises(ValidationError):  # date illisible
            services.create_slot(self.conn, self.tutor, debut="demain", fin="après-demain")
        with self.assertRaises(ForbiddenError):  # un élève ne publie pas de créneau
            services.create_slot(self.conn, self.eleve,
                                 debut=future(hour=16), fin=future(hour=17))

    def test_recurring_slots_skip_conflicts(self):
        make_slot(self.conn, self.tutor, days=7, hour=16)  # bloque la 1re occurrence
        result = services.generate_recurring_slots(
            self.conn, self.tutor, premier_debut=future(days=7, hour=16),
            duree_minutes=90, semaines=4)
        self.assertEqual(len(result["crees"]), 3)
        self.assertEqual(result["ignores_conflit"], 1)

    def test_delete_slot_rules(self):
        slot = make_slot(self.conn, self.tutor)
        stranger = make_tutor(self.conn, nom="Tuteur Tiers")
        with self.assertRaises(ForbiddenError):
            services.delete_slot(self.conn, stranger, slot["id"])
        services.book_slot(self.conn, self.eleve, slot["id"])
        with self.assertRaises(ConflictError):  # réservé : pas supprimable
            services.delete_slot(self.conn, self.tutor, slot["id"])


class TestBooking(Base):
    def test_book_and_double_booking_refused(self):
        slot = make_slot(self.conn, self.tutor)
        resa = services.book_slot(self.conn, self.eleve, slot["id"])
        self.assertEqual(resa["statut"], "confirmee")
        self.assertEqual(services.list_slots(self.conn), [])  # plus libre
        other = make_user(self.conn, nom="Élève Deux")
        with self.assertRaises(ConflictError):
            services.book_slot(self.conn, other, slot["id"])

    def test_unique_index_is_last_line_of_defense(self):
        """Même en contournant le code métier, la base refuse le doublon."""
        slot = make_slot(self.conn, self.tutor)
        services.book_slot(self.conn, self.eleve, slot["id"])
        other = make_user(self.conn, nom="Élève Deux")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO reservations(slot_id, eleve_id) VALUES (?,?)",
                (slot["id"], other["id"]))

    def test_tutor_cannot_book_and_unknown_slot(self):
        slot = make_slot(self.conn, self.tutor)
        with self.assertRaises(ForbiddenError):
            services.book_slot(self.conn, self.tutor, slot["id"])
        with self.assertRaises(NotFoundError):
            services.book_slot(self.conn, self.eleve, 999_999)

    def test_cancel_frees_slot_and_rebook(self):
        slot = make_slot(self.conn, self.tutor)
        resa = services.book_slot(self.conn, self.eleve, slot["id"])
        cancelled = services.cancel_reservation(self.conn, self.eleve, resa["id"])
        self.assertEqual(cancelled["statut"], "annulee")
        self.assertIsNone(cancelled["promu_depuis_liste_attente"])
        self.assertEqual(len(services.list_slots(self.conn)), 1)
        other = make_user(self.conn, nom="Élève Deux")
        services.book_slot(self.conn, other, slot["id"])  # re-réservable
        with self.assertRaises(ConflictError):  # double annulation
            services.cancel_reservation(self.conn, self.eleve, resa["id"])

    def test_cancel_permissions(self):
        slot = make_slot(self.conn, self.tutor)
        resa = services.book_slot(self.conn, self.eleve, slot["id"])
        stranger = make_user(self.conn, nom="Élève Tiers")
        with self.assertRaises(ForbiddenError):
            services.cancel_reservation(self.conn, stranger, resa["id"])
        # Le tuteur de la séance peut annuler.
        services.cancel_reservation(self.conn, self.tutor, resa["id"])


class TestWaitlist(Base):
    def test_waitlist_promotion_on_cancel(self):
        slot = make_slot(self.conn, self.tutor)
        resa = services.book_slot(self.conn, self.eleve, slot["id"])
        waiter1 = make_user(self.conn, nom="Attente Un")
        waiter2 = make_user(self.conn, nom="Attente Deux")
        self.assertEqual(
            services.join_waitlist(self.conn, waiter1, slot["id"])["position"], 1)
        self.assertEqual(
            services.join_waitlist(self.conn, waiter2, slot["id"])["position"], 2)
        with self.assertRaises(ConflictError):  # déjà inscrit
            services.join_waitlist(self.conn, waiter1, slot["id"])

        result = services.cancel_reservation(self.conn, self.eleve, resa["id"])
        promoted = result["promu_depuis_liste_attente"]
        self.assertEqual(promoted["eleve_id"], waiter1["id"])  # premier arrivé
        self.assertEqual(promoted["statut"], "confirmee")
        # Le créneau reste réservé (par le promu), waiter2 attend toujours.
        self.assertEqual(services.list_slots(self.conn), [])
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM waitlist").fetchone()[0], 1)

    def test_waitlist_on_free_slot_rejected_and_leave(self):
        slot = make_slot(self.conn, self.tutor)
        with self.assertRaises(ValidationError):
            services.join_waitlist(self.conn, self.eleve, slot["id"])
        services.book_slot(self.conn, make_user(self.conn, nom="Élève X"), slot["id"])
        services.join_waitlist(self.conn, self.eleve, slot["id"])
        services.leave_waitlist(self.conn, self.eleve, slot["id"])
        with self.assertRaises(NotFoundError):
            services.leave_waitlist(self.conn, self.eleve, slot["id"])


class TestSearch(Base):
    def setUp(self):
        super().setUp()
        self.physique = make_tutor(self.conn, matiere="Physique-Chimie",
                                   niveau="Terminale", tarif_h=30, ville="Lyon",
                                   nom="Tuteur Physique")
        make_slot(self.conn, self.tutor, days=3)
        make_slot(self.conn, self.physique, days=30)

    def test_filters(self):
        self.assertEqual(len(services.search_tutors(self.conn)), 2)
        maths = services.search_tutors(self.conn, matiere="mathématiques")
        self.assertEqual([t["id"] for t in maths], [self.tutor["id"]])
        self.assertEqual(
            [t["id"] for t in services.search_tutors(self.conn, ville="lyon")],
            [self.physique["id"]])
        self.assertEqual(
            [t["id"] for t in services.search_tutors(self.conn, tarif_max=25)],
            [self.tutor["id"]])
        self.assertEqual(
            [t["id"] for t in services.search_tutors(self.conn, niveau="terminale")],
            [self.physique["id"]])

    def test_availability_filter(self):
        soon = services.search_tutors(self.conn, disponible_avant=future(days=10))
        self.assertEqual([t["id"] for t in soon], [self.tutor["id"]])
        both = services.search_tutors(self.conn, disponible_avant=future(days=60))
        self.assertEqual(len(both), 2)

    def test_free_slot_count(self):
        maths = services.search_tutors(self.conn, matiere="Mathématiques")[0]
        self.assertEqual(maths["creneaux_libres"], 1)


class TestReviewsAndAdmin(Base):
    def test_review_after_session_only(self):
        slot = make_slot(self.conn, self.tutor)
        resa = services.book_slot(self.conn, self.eleve, slot["id"])
        with self.assertRaises(ValidationError):  # séance pas encore terminée
            services.add_review(self.conn, self.eleve, resa["id"], note=5)
        # On simule une séance passée en déplaçant le créneau dans le passé.
        self.conn.execute(
            "UPDATE slots SET debut='2020-01-01T10:00:00', fin='2020-01-01T11:00:00'"
            " WHERE id=?", (slot["id"],))
        review = services.add_review(self.conn, self.eleve, resa["id"],
                                     note=5, commentaire="Très clair.")
        self.assertEqual(review["note"], 5)
        with self.assertRaises(ConflictError):  # un seul avis
            services.add_review(self.conn, self.eleve, resa["id"], note=4)
        tutor = services.get_tutor(self.conn, self.tutor["id"])
        self.assertEqual(tutor["note_moyenne"], 5.0)
        self.assertEqual(tutor["nb_avis"], 1)

    def test_admin_stats_requires_admin(self):
        with self.assertRaises(ForbiddenError):
            services.admin_stats(self.conn, self.eleve)
        # Admin créé hors inscription publique, comme documenté.
        from app import auth
        cur = self.conn.execute(
            "INSERT INTO users(email, nom, password_hash, role) VALUES (?,?,?,'admin')",
            ("admin@exemple.fr", "Admin", auth.hash_password("motdepasse-admin")))
        admin = self.conn.execute(
            "SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
        stats = services.admin_stats(self.conn, admin)
        self.assertEqual(stats["tuteurs"], 1)
        self.assertEqual(stats["eleves"], 1)


class TestSchema(Base):
    def test_foreign_keys_enforced(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO slots(tutor_id, debut, fin) VALUES (999999, ?, ?)",
                (future(), future(hour=17)))

    def test_check_constraints(self):
        with self.assertRaises(sqlite3.IntegrityError):  # fin <= début
            self.conn.execute(
                "INSERT INTO slots(tutor_id, debut, fin) VALUES (?,?,?)",
                (self.tutor["id"], future(hour=17), future(hour=16)))
        with self.assertRaises(sqlite3.IntegrityError):  # rôle inconnu
            self.conn.execute(
                "INSERT INTO users(email, nom, password_hash, role)"
                " VALUES ('x@exemple.fr','X X','h','superuser')")


if __name__ == "__main__":
    unittest.main()
