# Tutorat RDV — plateforme de réservation de cours de tutorat

Un tuteur publie ses créneaux, un élève les réserve, et le **double-booking
est impossible** — y compris quand plusieurs élèves cliquent « Réserver » à
la même seconde. Recherche de tuteurs par matière, niveau, ville et
disponibilité, liste d'attente avec promotion automatique en cas
d'annulation, avis après séance et export calendrier `.ics`.

Projet réalisé par **Sofiane**, étudiant en licence informatique à
l'Université Paris Cité, comme projet personnel d'apprentissage et de
portfolio. Il est fonctionnel de bout en bout, mais ce n'est pas un service
en production : voir [Limites honnêtes](#limites-honnêtes).

**Zéro dépendance externe** : Python 3.11+ et sa bibliothèque standard
uniquement (`http.server`, `sqlite3`, `hashlib`). Rien à installer.

## Fonctionnalités

- **Comptes et rôles** : élève, tuteur, admin. Mots de passe hachés avec
  PBKDF2-HMAC-SHA256 salé (210 000 itérations), sessions par token opaque
  dont seule l'empreinte SHA-256 est stockée en base, expiration 7 jours.
- **Profils tuteurs** : matière, niveau, tarif horaire, ville, présentation,
  note moyenne issue des avis.
- **Recherche/filtres** : matière, niveau, ville, texte libre, tarif max,
  « disponible avant le … », nombre de créneaux libres par tuteur.
- **Créneaux** : ponctuels ou **récurrents hebdomadaires** (génération d'une
  série, occurrences en conflit ignorées et comptées), détection de
  chevauchement par tuteur.
- **Réservation atomique** : transaction `BEGIN IMMEDIATE` + index unique
  partiel en base — voir [le point technique central](#le-point-technique-central--pas-de-double-booking).
- **Annulation + liste d'attente** : à l'annulation, le premier élève en
  attente obtient le créneau, dans la même transaction.
- **Avis** : l'élève note la séance (1 à 5) une fois celle-ci terminée.
- **Export iCalendar** (`.ics`, RFC 5545) des réservations confirmées,
  importable dans Google/Apple Calendar ou Thunderbird.
- **Frontend web** vanilla (HTML/CSS/JS, aucun framework) servi par l'app.
- **API JSON** documentée ci-dessous, erreurs structurées avec codes stables.

## Architecture

```
┌─────────────────────────────┐        ┌──────────────────────────────┐
│  Navigateur                 │  HTTP  │  app/api.py                  │
│  static/index.html          ├───────►│  ThreadingHTTPServer         │
│  static/app.js  (vanilla)   │  JSON  │  routage, auth Bearer,       │
│  static/styles.css          │◄───────┤  traduction erreurs → HTTP   │
└─────────────────────────────┘        └──────────────┬───────────────┘
                                                      │ appels Python
                                       ┌──────────────▼───────────────┐
                                       │  app/services.py             │
                                       │  règles métier (sans HTTP)   │
                                       │  app/auth.py   (PBKDF2,      │
                                       │                 sessions)    │
                                       │  app/ics.py    (RFC 5545)    │
                                       └──────────────┬───────────────┘
                                                      │ 1 connexion / requête
                                       ┌──────────────▼───────────────┐
                                       │  app/db.py → SQLite          │
                                       │  schéma versionné (migrations│
                                       │  via PRAGMA user_version),   │
                                       │  FK, UNIQUE, CHECK, index    │
                                       │  unique partiel anti-doublon │
                                       └──────────────────────────────┘
```

```
tutorat-rdv/
├── app/
│   ├── __main__.py   # point d'entrée CLI (python3 -m app)
│   ├── api.py        # serveur HTTP, routage, JSON, fichiers statiques
│   ├── services.py   # règles métier : comptes, créneaux, réservations…
│   ├── auth.py       # hachage PBKDF2, tokens de session
│   ├── db.py         # schéma SQLite versionné et migrations
│   ├── ics.py        # export iCalendar
│   ├── errors.py     # erreurs métier → codes HTTP
│   └── seed.py       # données de démonstration fictives
├── static/           # frontend vanilla (index.html, app.js, styles.css)
├── tests/            # 40 tests unittest (voir plus bas)
├── Dockerfile
├── Makefile
└── .github/workflows/ci.yml
```

La couche métier (`services.py`) ne connaît ni HTTP ni JSON : elle reçoit
une connexion SQLite et lève des exceptions typées. L'API n'est qu'une
couche de traduction. C'est ce qui permet de tester les règles métier
directement, sans serveur.

## Le point technique central : pas de double-booking

Trois lignes de défense, de la plus « applicative » à la plus « physique » :

1. **Transaction `BEGIN IMMEDIATE`** dans `book_slot()` : le verrou
   d'écriture SQLite est pris dès le début, donc deux réservations
   concurrentes se sérialisent au lieu de s'entrelacer. La vérification
   « créneau libre ? » et l'insertion sont dans la même transaction.
2. **Index unique partiel** en base :
   `CREATE UNIQUE INDEX … ON reservations(slot_id) WHERE statut='confirmee'`.
   Même si le code applicatif avait un bug, SQLite refuse physiquement une
   deuxième réservation confirmée sur le même créneau.
3. **Chaque requête HTTP ouvre sa propre connexion** : la concurrence entre
   requêtes est donc réelle, pas simulée par un verrou Python.

Le test `tests/test_concurrency.py` le prouve : 8 threads, 8 connexions,
départ simultané (`threading.Barrier`), un seul créneau → exactement
1 réservation confirmée et 7 conflits propres (HTTP 409), aucune erreur
SQLite brute. Un autre test vérifie que même une insertion SQL directe,
contournant tout le code métier, est rejetée par l'index unique.

## Installation et lancement

Prérequis : Python 3.11 ou plus. Rien d'autre.

```bash
git clone https://github.com/x0Sofiane/tutorat-rdv.git
cd tutorat-rdv

# (optionnel) données de démonstration fictives : 3 tuteurs, 1 élève
python3 -m app.seed

# lancer le serveur
python3 -m app            # http://127.0.0.1:8000
```

Ouvrez <http://127.0.0.1:8000>. Avec les données de démo, connectez-vous
avec `eleve@exemple.fr` / `demo1234` (compte fictif, démo locale
uniquement) ou créez votre propre compte élève/tuteur.

Options : `python3 -m app --host 0.0.0.0 --port 8080 --db ma-base.db`
(ou variables d'environnement `HOST`, `PORT`, `TUTORAT_DB`).
Raccourcis : `make run`, `make seed`, `make test`.

### Docker

```bash
docker build -t tutorat-rdv .
docker run --rm -p 8000:8000 -v tutorat-data:/data tutorat-rdv
```

L'image tourne en utilisateur non-root, la base SQLite vit dans le volume
`/data`, et un `HEALTHCHECK` interroge `/api/health`.

### Créer un administrateur

L'inscription publique ne permet pas d'obtenir le rôle `admin` (c'est
volontaire). Un admin se crée hors ligne, directement en base :

```bash
python3 - <<'EOF'
from app.db import connect
from app import auth
conn = connect("tutorat.db")
conn.execute(
    "INSERT INTO users(email, nom, password_hash, role) VALUES (?,?,?,'admin')",
    ("admin@exemple.fr", "Admin", auth.hash_password("changez-moi-vite")))
EOF
```

## API JSON

Base : `http://127.0.0.1:8000`. Corps et réponses en JSON (UTF-8).
Authentification : en-tête `Authorization: Bearer <token>` (token renvoyé
par l'inscription/connexion). Dates : ISO 8601, interprétées en UTC
(ex. `2027-01-15T16:00:00`).

| Méthode | Route | Auth | Description |
|---|---|---|---|
| GET | `/api/health` | — | État du service |
| POST | `/api/auth/inscription` | — | `{email, nom, password, role}` → 201 `{utilisateur, token}` |
| POST | `/api/auth/connexion` | — | `{email, password}` → `{utilisateur, token}` |
| POST | `/api/auth/deconnexion` | Bearer | Révoque la session |
| GET | `/api/moi` | Bearer | Utilisateur courant |
| PUT | `/api/profil-tuteur` | tuteur | Crée/met à jour le profil public |
| GET | `/api/tuteurs` | — | Recherche : `?matiere=&niveau=&ville=&q=&tarif_max=&disponible_avant=` |
| GET | `/api/tuteurs/{id}` | — | Fiche d'un tuteur |
| GET | `/api/creneaux` | — | Créneaux libres : `?matiere=&niveau=&tutor_id=&apres=&avant=` |
| POST | `/api/creneaux` | tuteur | `{debut, fin, lieu}` → 201 |
| POST | `/api/creneaux/recurrents` | tuteur | `{premier_debut, duree_minutes, semaines, lieu}` |
| DELETE | `/api/creneaux/{id}` | tuteur/admin | Retire un créneau libre |
| POST | `/api/reservations` | élève | `{slot_id}` → 201, ou 409 si déjà réservé |
| POST | `/api/reservations/{id}/annuler` | concerné/admin | Annule ; promeut la liste d'attente |
| POST | `/api/reservations/{id}/avis` | élève | `{note, commentaire}` après la séance |
| POST | `/api/creneaux/{id}/liste-attente` | élève | Rejoint la liste d'attente → `{position}` |
| DELETE | `/api/creneaux/{id}/liste-attente` | élève | Quitte la liste d'attente |
| GET | `/api/mes-reservations` | Bearer | Mes réservations (élève) ou mon agenda (tuteur) |
| GET | `/api/export.ics` | Bearer | Calendrier iCalendar des séances confirmées |
| GET | `/api/admin/stats` | admin | Compteurs globaux |

### Erreurs

Format unique : `{"erreur": "<message lisible>", "code": "<code stable>"}`.

| HTTP | `code` | Signification |
|---|---|---|
| 400 | `validation` | Données invalides (date, e-mail, mot de passe trop court…) |
| 401 | `non_authentifie` | Token absent, expiré, ou identifiants incorrects |
| 403 | `interdit` | Rôle insuffisant ou ressource d'autrui |
| 404 | `introuvable` | Route ou ressource inconnue |
| 409 | `conflit` | Double-booking, chevauchement, e-mail déjà inscrit… |
| 500 | `interne` | Erreur inattendue (détail journalisé côté serveur uniquement) |

### Exemples curl

```bash
# S'inscrire comme élève et récupérer le token
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/auth/inscription \
  -H 'Content-Type: application/json' \
  -d '{"email":"eleve@exemple.fr","nom":"Élève Démo","password":"motdepasse1","role":"eleve"}' \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["token"])')

# Chercher des tuteurs de maths disponibles
curl -s 'http://127.0.0.1:8000/api/tuteurs?matiere=math&tarif_max=25'

# Lister les créneaux libres, puis réserver le créneau n° 1
curl -s http://127.0.0.1:8000/api/creneaux
curl -s -X POST http://127.0.0.1:8000/api/reservations \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"slot_id": 1}'

# Exporter ses séances en .ics
curl -s http://127.0.0.1:8000/api/export.ics \
  -H "Authorization: Bearer $TOKEN" -o mes-seances.ics
```

## Tests

```bash
python3 -m unittest discover -s tests -t . -v
```

40 tests, aucune dépendance (base SQLite en mémoire ou temporaire) :

- `test_auth.py` — format et vérification du hachage, sels distincts,
  inscription/connexion, e-mail en double, sessions (révocation,
  expiration, token jamais stocké en clair), validations.
- `test_services.py` — conflits de créneaux, créneaux récurrents,
  double-booking refusé, index unique comme dernière ligne de défense,
  annulation et re-réservation, liste d'attente et promotion, recherche et
  filtres, avis, statistiques admin, contraintes FK/CHECK du schéma.
- `test_concurrency.py` — 8 réservations simultanées sur un créneau,
  exactement un gagnant.
- `test_api.py` — HTTP de bout en bout sur un vrai serveur (port éphémère) :
  parcours complet inscription → profil → créneau → réservation → 409 →
  liste d'attente → annulation/promotion → export ICS, codes d'erreur,
  JSON malformé, protection anti path-traversal des fichiers statiques.
- `test_ics.py` — structure RFC 5545, CRLF, échappement, pliage à 75 octets.

La CI GitHub Actions (`.github/workflows/ci.yml`) lance la suite sur
Python 3.11, 3.12 et 3.13 à chaque push et pull request.

## Choix techniques, et pourquoi

- **Bibliothèque standard uniquement.** Objectif d'apprentissage : comprendre
  ce qu'un framework fait pour nous (routage, sessions, transactions) en
  l'écrivant. Bénéfice concret : installation en zéro étape, tests qui
  tournent partout, image Docker minimale. Le prix à payer est listé dans
  les limites.
- **SQLite plutôt qu'un serveur de base de données.** Le volume visé
  (quelques centaines d'utilisateurs) est très en dessous de ses limites,
  et ses transactions + contraintes suffisent à garantir l'invariant
  central. Le schéma est versionné (`PRAGMA user_version`, migrations
  numérotées et atomiques) pour pouvoir évoluer sans repartir de zéro.
- **Intégrité dans la base, pas seulement dans le code.** FK, `UNIQUE`,
  `CHECK` et index unique partiel : les règles critiques tiennent même en
  cas de bug applicatif ou d'accès concurrent.
- **PBKDF2-HMAC-SHA256** (210 000 itérations, sel par utilisateur, format
  auto-descriptif) plutôt qu'un hash rapide : c'est la recommandation OWASP
  quand Argon2/bcrypt ne sont pas disponibles dans la bibliothèque standard.
- **Tokens de session opaques** plutôt que JWT : révocation immédiate à la
  déconnexion, et seule l'empreinte SHA-256 du token est stockée.
- **Frontend vanilla** : pas de build, pas de `node_modules`, le serveur
  sert trois fichiers statiques. Suffisant pour cette interface.

## Limites honnêtes

- **Pas de HTTPS intégré** : à placer derrière un reverse-proxy (Caddy,
  nginx…) pour tout déploiement réel. Sans cela, tokens et mots de passe
  transitent en clair sur le réseau.
- **Dates en UTC sans fuseaux horaires** : les heures saisies sont
  interprétées en UTC et affichées telles quelles. Gérer proprement les
  fuseaux (et les changements d'heure) est un chantier à part entière.
- **Pas de limitation de débit** sur la connexion : un déploiement public
  devrait ajouter un rate-limiting anti-force-brute.
- **Pas d'e-mails** (confirmation, rappel, réinitialisation de mot de
  passe) ni de **paiement** : hors périmètre de ce projet.
- **SQLite = un seul écrivain à la fois** : parfait à cette échelle, mais
  un trafic important exigerait PostgreSQL (la couche `services.py` est
  isolée pour rendre cette migration envisageable).
- **Le token frontend est en `sessionStorage`** : acceptable pour une démo,
  un cookie `HttpOnly` + protection CSRF serait préférable en production.
- Interface volontairement simple : pas de pagination (plafond de 500
  créneaux par liste), pas d'upload de photo, accessibilité basique.

## Feuille de route

- [ ] Fuseaux horaires de bout en bout (saisie locale, stockage UTC)
- [ ] Réinitialisation de mot de passe et rappels par e-mail
- [ ] Limitation de débit sur l'authentification
- [ ] Cookie de session `HttpOnly` + CSRF, en-têtes de sécurité complets
- [ ] Pagination et tri de la recherche
- [ ] Messagerie élève ↔ tuteur autour d'une réservation
- [ ] Migration PostgreSQL + déploiement derrière reverse-proxy HTTPS

## Auteur et licence

**Sofiane** ([@x0Sofiane](https://github.com/x0Sofiane)) — étudiant en
licence informatique à l'Université Paris Cité. Projet personnel
d'apprentissage : retours et suggestions bienvenus via les issues.

Licence [MIT](LICENSE) © 2026 Sofiane.
