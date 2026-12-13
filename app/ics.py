"""Export iCalendar (RFC 5545) des réservations.

Permet à un élève ou un tuteur d'importer ses séances dans Google Calendar,
Apple Calendar, Thunderbird, etc. Points de conformité gérés ici :
- fins de ligne CRLF obligatoires ;
- échappement de ``\\``, ``;``, ``,`` et des retours à la ligne ;
- pliage (folding) des lignes à 75 octets maximum, sans couper un caractère
  UTF-8 multi-octets ;
- dates en UTC au format ``YYYYMMDDTHHMMSSZ``.
"""

from __future__ import annotations

from datetime import datetime, timezone


def _escape(text: str) -> str:
    return (
        str(text)
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> str:
    """Plie une ligne à 75 octets (RFC 5545 §3.1), continuation par un espace."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    chunks: list[str] = []
    current = ""
    size = 0
    limit = 75
    for char in line:
        char_size = len(char.encode("utf-8"))
        if size + char_size > limit:
            chunks.append(current)
            current = " " + char
            size = 1 + char_size
            limit = 75
        else:
            current += char
            size += char_size
    chunks.append(current)
    return "\r\n".join(chunks)


def _utc_stamp(iso: str) -> str:
    """Convertit une date ISO (naïve = UTC par convention du projet) en stamp ICS."""
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.strftime("%Y%m%dT%H%M%SZ")


def reservations_to_ics(reservations: list[dict], calendar_name: str = "Tutorat RDV") -> str:
    """Construit un calendrier .ics à partir de réservations (dicts).

    Chaque réservation doit fournir : ``id``, ``debut``, ``fin``, ``lieu``,
    ``matiere``, ``tuteur_nom`` et ``eleve_nom``.
    """
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Tutorat RDV//FR",
        f"X-WR-CALNAME:{_escape(calendar_name)}",
    ]
    for r in reservations:
        summary = f"Tutorat {r['matiere']} avec {r['tuteur_nom']}"
        description = (
            f"Séance de tutorat ({r['matiere']}) — "
            f"tuteur : {r['tuteur_nom']}, élève : {r['eleve_nom']}."
        )
        lines += [
            "BEGIN:VEVENT",
            f"UID:reservation-{r['id']}@tutorat-rdv",
            f"DTSTAMP:{now}",
            f"DTSTART:{_utc_stamp(r['debut'])}",
            f"DTEND:{_utc_stamp(r['fin'])}",
            f"SUMMARY:{_escape(summary)}",
            f"LOCATION:{_escape(r.get('lieu') or 'en ligne')}",
            f"DESCRIPTION:{_escape(description)}",
            "STATUS:CONFIRMED",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
