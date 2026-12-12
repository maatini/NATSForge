# Web-App: Aufgabenverwaltung

Alle Befehle hier beziehen sich auf `examples/web-app/`, nicht auf das NATSForge-Stammverzeichnis. Der [Factory-Vertrag](factory.toml) ruft `mvn test` mit Maven im `PATH` auf. Die manuellen Wrapper- und Frontend-Tests unten sind davon unabhängig. [Zum Testvertrag](../../docs/TARGET-CONTRACT.md).

Kleine, vollständig lauffähige Full-Stack-App zur Verwaltung von Aufgaben
(Single-User, lokal). Browser → Angular-Frontend → REST-API →
Spring-Boot-Backend → PostgreSQL. Aufgaben werden persistent in der
Datenbank gespeichert und überleben einen Backend-Neustart.

## Versionen (fixiert, stabile Releases)

| Bestandteil | Version |
| --- | --- |
| Java | 21 (LTS) |
| Spring Boot | 4.2.0 (`spring-boot-starter-parent` in `pom.xml`) |
| Maven | 3.9.10 über den Wrapper (`./mvnw`, `.mvn/`) |
| Node.js | 22 LTS (erfüllt die Angular-22-Engines `^22.22.3 \|\| ^24.15.0 \|\| >=26.0.0`) |
| Angular / Angular Material / CDK | 22.3.3 (CLI 22.3.1), fixiert über `frontend/package-lock.json` |
| PostgreSQL | 17 (Docker-Image `postgres:17-alpine` in `compose.yaml`) |

Keine Release Candidates, Milestones oder Snapshots.

## Voraussetzungen

- [mise](https://mise.jdx.dev/) (bevorzugt): richtet die gepinnte
  Toolchain (Java 21, Node 22) aus der `mise.toml` im Repository-Root
  ein — ein Befehl genügt:

  ```sh
  mise install
  ```

  PostgreSQL (17) und Maven werden bewusst nicht über mise verwaltet:
  PostgreSQL bleibt in `compose.yaml`, Maven bleibt der Wrapper
  (`./mvnw`). Alle mise-Tasks sind nur dünne Wrapper um die unten
  dokumentierten Befehle; die manuellen Befehle bleiben gleichwertig
  gültig.

- Docker mit Compose v2
- Alternativ zu mise: JDK 21 (LTS) und Node.js 22 LTS inkl. npm manuell

## Start (von leerer Datenbank bis zur App)

Mit mise (nach `mise install`; bei Bedarf vorher `cp .env.example .env`,
die Defaults in `.env.example`/`application.yml`/`compose.yaml` greifen
auch ohne eigene `.env`):

```sh
mise run install-frontend   # einmalig: Abhängigkeiten aus der Lockfile
mise run db-up              # docker compose up -d
mise run backend            # Terminal 1: ./mvnw spring-boot:run
mise run frontend           # Terminal 2: npm --prefix frontend start
mise run db-down            # docker compose down (ohne -v, Daten bleiben)
```

Manuell äquivalent (mise ist optional):

1. Optional `.env` anlegen: `cp .env.example .env`

2. Datenbank starten (`mise run db-up`):

   ```sh
   docker compose up -d
   ```

   Die Datenbank bindet nur an `127.0.0.1:5432` und speichert die Daten
   in dem benannten Volume `web-app-db-data`. Zugangsdaten stehen in
   `.env.example` (für den lokalen Betrieb); eine echte `.env` ist per
   `.gitignore` ausgeschlossen.

3. Backend starten (Terminal 1, `mise run backend`):

   ```sh
   ./mvnw spring-boot:run
   ```

   Das Backend läuft auf `http://127.0.0.1:8080`, legt das Schema über
   die Flyway-Migration `V1__create_tasks.sql` an und prüft es mit
   `ddl-auto: validate`.

4. Frontend starten (Terminal 2, `mise run frontend`; vorher einmalig
   `mise run install-frontend`):

   ```sh
   npm --prefix frontend start
   ```

   Das Frontend läuft auf `http://localhost:4200` und ruft die API über
   die Proxy-Konfiguration `frontend/proxy.conf.json` auf
   (`127.0.0.1:8080`) — keine hartcodierte Backend-Adresse im Code.

Alternativ kann statt `./mvnw` ein installiertes `mvn` verwendet werden
(`mvn spring-boot:run`); der Wrapper macht die Installation nicht nötig.

## Umgebungsvariablen

| Variable | Bedeutung | Lokaler Default (`application.yml` / Compose) |
| --- | --- | --- |
| `DB_URL` | JDBC-URL der PostgreSQL-Datenbank | `jdbc:postgresql://127.0.0.1:5432/webapp` |
| `DB_USERNAME` | Datenbankbenutzer | `webapp` |
| `DB_PASSWORD` | Datenbankpasswort | `webapp` (nur lokal) |
| `DB_NAME` | Datenbankname (nur Compose) | `webapp` |

## Tests und Build

```sh
./mvnw test                       # mise run test-backend
npm --prefix frontend test        # mise run test-frontend
npm --prefix frontend run build   # mise run build-frontend
```

Alle mise-Tasks (`mise tasks ls`):

| Task | Befehl |
| --- | --- |
| `db-up` / `db-down` | `docker compose up -d` / `docker compose down` |
| `backend` | `./mvnw spring-boot:run` |
| `frontend` | `npm --prefix frontend start` |
| `install-frontend` | `npm --prefix frontend ci` |
| `test-backend` / `test-frontend` / `build-frontend` | `./mvnw test`, `npm --prefix frontend test`, `npm --prefix frontend run build` |

Die Backend-Tests laufen ohne Docker gegen eine isolierte
In-Memory-Datenbank (H2, Spring-Profil `test`, `create-drop`) und sind
damit deterministisch. Der Produktions-Build des Frontends entsteht
unter `frontend/dist/`.

## API

Basis `/api/tasks` (JSON, DTOs — niemals die JPA-Entity):

| Endpunkt | Beschreibung |
| --- | --- |
| `GET /api/tasks` | Liste; optional `?status=offen\|erledigt` und `?q=<Text>` (Teilzeichenkette im Titel, ohne Groß-/Kleinschreibung) |
| `GET /api/tasks/{id}` | Eine Aufgabe oder `404` |
| `POST /api/tasks` | Anlegen, Erfolg `201` inkl. `id` und Zeitstempeln |
| `PUT /api/tasks/{id}` | `title`, `description`, `dueDate` ersetzen; `404` bei unbekannter ID |
| `PATCH /api/tasks/{id}/status` | Status setzen (Body-Feld `status`) |
| `DELETE /api/tasks/{id}` | Löschen, Erfolg `204` |

Ungültige Eingaben (leerer/zu langer Titel, zu lange Beschreibung,
unbekannter Status, falsches Datumsformat) werden mit `400` und
`ProblemDetail`-Fehlerantwort abgelehnt.

## Abnahme-Checkliste (professionelle UI)

- [x] Einheitliches Designsystem aus zentralen Tokens in
  `frontend/src/styles.scss` (eine Primärfarbe, neutrale Flächen,
  semantische Farben für Erfolg/Warnung/Fehler, Typografie- und
  4-/8-Punkte-Abstands-Skala, Radien) — keine verstreuten Hex-Werte
  oder Inline-Styles in Komponenten.
- [x] Konsistente Angular-Material-Komponenten (Toolbar, Karten, Chips,
  Formularfelder, Buttons, Datepicker, Dialog, Snackbar, Spinner);
  Icons ausschließlich aus dem Material-Icon-Set, keine Emojis.
- [x] Vollständige Zustände: Ladezustand (Bedienelemente deaktiviert,
  kein Doppel-Absenden), Leerzustand („Noch keine Aufgaben“) mit
  Handlungsaufforderung, Fehlerzustand mit Meldung und
  „Erneut versuchen“, Snackbar-Erfolgsmeldung nach Anlegen, Bearbeiten,
  Statuswechsel und Löschen. Nach Fehlern bleibt die Eingabe erhalten.
- [x] Formular-UX: sichtbare Labels, Pflichtfeld markiert, Hinweise am
  Feld, Validierung beim Verlassen des Feldes und beim Absenden,
  Feldfehler in klarer Sprache, Server-`400`-Fehler an den Feldern,
  Fokussprung auf das erste fehlerhafte Feld, Absenden per Enter,
  Abbrechen fragt nur bei geänderten Eingaben nach.
- [x] Barrierefreiheit (WCAG-2.2-AA-Orientierung): vollständig per
  Tastatur bedienbar, sichtbarer Fokusindikator, `aria-label` an allen
  Icon-Buttons, Status immer mit Textlabel (nie nur über Farbe),
  semantisches HTML (`header/main/nav`, Überschriftenhierarchie),
  Textkontraste mindestens 4,5:1, `prefers-reduced-motion` schaltet
  Animationen ab, Dark-Variante per `prefers-color-scheme`.
- [x] Responsiv: Mobile-first-Layout ohne horizontales Scrollen bei
  ca. 360/768/1280 px, Touch-Ziele mindestens 44×44 px; die
  Aufgabenliste wechselt auf kleinen Bildschirmen in Kartenzeilen
  (kein horizontales Scrollen).
- [x] Deutsche, einheitliche Sprache („Aufgabe“, „Erledigt“,
  „Fällig am“), Datums- und Zeitangaben in `de-DE`-Formatierung,
  keine Platzhalter- oder Debug-Texte.
- [x] Kompletter Arbeitszyklus (anlegen, ansehen, bearbeiten,
  erledigen, löschen) ist auch nur mit der Tastatur bedienbar; bei
  gestopptem Backend zeigt die Liste den Fehlerzustand mit
  „Erneut versuchen“ statt eines weißen Bildschirms.

## Persistenz-Nachweis

Mit `docker compose` gestarteter PostgreSQL, Backend und Frontend
gestartet, per UI eine Aufgabe angelegt, Backend gestoppt und neu
gestartet — die Aufgabe ist unverändert in der Liste vorhanden, weil
die Daten im benannten Docker-Volume liegen (nicht nur im
Prozessspeicher oder im Browser).
