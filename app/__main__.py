"""Point d'entrée : ``python3 -m app [--host H] [--port P] [--db FICHIER]``.

Les variables d'environnement ``HOST``, ``PORT`` et ``TUTORAT_DB`` sont
respectées (utile en conteneur), les arguments CLI ont priorité.
"""

from __future__ import annotations

import argparse
import os

from .api import serve


def main() -> None:
    parser = argparse.ArgumentParser(description="Serveur Tutorat RDV")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument("--db", default=os.environ.get("TUTORAT_DB", "tutorat.db"))
    args = parser.parse_args()
    serve(host=args.host, port=args.port, db_path=args.db)


if __name__ == "__main__":
    main()
