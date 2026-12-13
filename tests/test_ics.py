"""Tests de l'export iCalendar (RFC 5545)."""

import unittest

from app.ics import reservations_to_ics

RESA = {
    "id": 42, "debut": "2027-01-15T16:00:00", "fin": "2027-01-15T17:30:00",
    "lieu": "Paris 6e, salle B; bâtiment A", "matiere": "Mathématiques",
    "tuteur_nom": "Léa Martin", "eleve_nom": "Élève Un",
}


class TestIcs(unittest.TestCase):
    def test_structure_and_crlf(self):
        ics = reservations_to_ics([RESA])
        self.assertTrue(ics.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertTrue(ics.endswith("END:VCALENDAR\r\n"))
        self.assertIn("BEGIN:VEVENT\r\n", ics)
        self.assertIn("UID:reservation-42@tutorat-rdv", ics)
        self.assertIn("DTSTART:20270115T160000Z", ics)
        self.assertIn("DTEND:20270115T173000Z", ics)
        # Aucune fin de ligne LF « nue » (CRLF obligatoire).
        self.assertNotIn("\n", ics.replace("\r\n", ""))

    def test_escaping(self):
        ics = reservations_to_ics([RESA])
        # Virgule et point-virgule du lieu doivent être échappés.
        self.assertIn("Paris 6e\\, salle B\\; bâtiment A", ics)

    def test_line_folding_75_octets(self):
        long_resa = dict(RESA, matiere="Mathématiques " * 12,
                         tuteur_nom="Un Nom De Tuteur Extrêmement Long " * 3)
        ics = reservations_to_ics([long_resa])
        for line in ics.split("\r\n"):
            self.assertLessEqual(len(line.encode("utf-8")), 75, line)
        # Le dépliage (retrait de CRLF + espace) restitue le contenu.
        unfolded = ics.replace("\r\n ", "")
        self.assertIn("SUMMARY:Tutorat Mathématiques", unfolded)

    def test_empty_calendar(self):
        ics = reservations_to_ics([])
        self.assertIn("BEGIN:VCALENDAR", ics)
        self.assertNotIn("VEVENT", ics)


if __name__ == "__main__":
    unittest.main()
