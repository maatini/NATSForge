# Web-App mit Spring Boot und Angular erstellen (Ticket: `web-app`)

## Beschreibung

Erstelle eine kleine, vollständig lauffähige Web-App zur Verwaltung von
Aufgaben (Task-Liste) als Beispiel-Projekt in `examples/web-app`. Das
Zielprojekt wird beim Lauf über „Create new target“ im Monitor mit dem
Namen `web-app` angelegt (Stack-Erkennung: Java, u. a. über `pom.xml`
und Spring Boot im Tickettext).

Die App besteht aus einem Spring-Boot-Backend mit REST-API und
persistenter Datenbank sowie einem Angular-Frontend. Daten werden im
Backend in einer Datenbank gehalten — nicht nur im Speicher des
Prozesses und nicht im Browser. Nach einem Neustart des Backends sind
alle zuvor angelegten Aufgaben weiterhin vorhanden.

Die App läuft lokal (Single-User, ohne Accounts). Anwender legen
Aufgaben an, sehen sie in einer Liste, öffnen sie im Detail, bearbeiten,
löschen und markieren sie als erledigt; die Liste lässt sich nach Status
filtern und nach Titel durchsuchen.

Ein Datensatz („Aufgabe“) hat folgende Felder:

| Feld | Typ | Regeln |
| --- | --- | --- |
| `id` | Zahl | serverseitig vergeben, unveränderlich |
| `title` | Zeichenkette | Pflicht, nicht leer, max. 200 Zeichen |
| `description` | Zeichenkette | optional, max. 2.000 Zeichen |
| `status` | `offen` \| `erledigt` | Default `offen` |
| `dueDate` | Datum | optional, Format `YYYY-MM-DD` |
| `createdAt` / `updatedAt` | Zeitstempel | serverseitig gesetzt |

## Ziele

- **Lauffähige Full-Stack-App:** Browser → Angular-Frontend → REST-API →
  Spring-Boot-Backend → Datenbank. Ein vollständiger Arbeitszyklus
  (anlegen, ansehen, bearbeiten, erledigen, löschen) ist per Klick
  bedienbar.
- **Datenhaltung im Backend:** Aufgaben liegen persistent in einer
  Datenbank (PostgreSQL); sie überleben einen Backend-Neustart. Die
  Datenbank ist die einzige Datenquelle der API — kein Zustand nur im
  Prozessspeicher, kein `localStorage` als Ablage.
- **Aktuelle Versionen:** Backend und Frontend werden mit den zum
  Implementierungszeitpunkt aktuellen, stabilen Versionen gebaut
  (siehe „Technische Hinweise“ — keine Release Candidates, Milestones
  oder sonstigen Pre-Releases).
- **Klare, testbare Trennung:** schlanke REST-API mit DTOs und
  Validierung im Backend; das Frontend enthält keine Geschäftslogik und
  keine eigene „Datenbank“, sondern ruft ausschließlich die API.
- **Professionelle UI:** Die Oberfläche genügt professionellen
  Ansprüchen — konsistentes Designsystem, vollständige Zustände
  (Laden/Leer/Fehler/Erfolg), barrierearme und responsiv nutzbare
  Bedienung — und sieht nicht nach Scaffold- oder Demo-Platzhalter aus
  (verbindliche Kriterien unter „Frontend“ und in der DoD).
- **Tests zuerst:** Backend-Tests (JUnit 5 / Spring Test) und
  Frontend-Tests werden vom Tester-Agenten geschrieben, bevor der
  Builder die Implementierung liefert; beide Test-Suiten und der
  Frontend-Build sind grün (siehe Definition of Done).
- **Einfacher lokaler Start:** Datenbank per `docker compose` im
  Zielprojekt, Backend und Frontend mit je einem dokumentierten Befehl
  startbar; alle Einstellungen kommen aus Umgebungsvariablen bzw.
  `application.yml`, keine Secrets im Repo.

## Nicht-Ziele

- **Keine Authentifizierung / kein Autorisierungskonzept:** keine
  Accounts, keine Rollen oder Rechte, keine Sitzungen. Die App ist für
  einen lokalen Single-User-Betrieb gedacht.
- **Kein Produktiv-Deployment:** keine Cloud-, Kubernetes- oder
  CI/CD-Einrichtung, kein Load Balancing, keine Hochverfügbarkeit. Der
  Start erfolgt nur lokal (Docker Compose für die Datenbank, Dev-Server
  bzw. lokaler Prozess für Backend und Frontend).
- **Keine Microservices / keine verteilte Architektur:** ein Backend-
  Prozess (Monolith) und eine Frontend-App; keine Service-Discovery,
  kein API-Gateway, keine Message-Queues.
- **Keine Echtzeit- oder Offline-Funktionen:** keine WebSockets/SSE,
  kein Polling-Zwang, keine PWA-/Offline-Fähigkeit, keine
  Browser-Benachrichtigungen.
- **Keine weiteren Fachfunktionen:** keine Anhänge/Dateiuploads, keine
  Kommentare, keine Tags/Kategorien, keine wiederkehrenden Aufgaben,
  keine Erinnerungen/E-Mails, keine Statistiken oder Berichte, kein
  Import/Export (CSV o. Ä.), keine Anbindung externer Systeme oder
  fremder APIs.
- **Keine Internationalisierung:** ausschließlich deutsche
  Oberflächentexte; kein i18n-Framework, keine weiteren Sprachen.
- **Kein UI-Selbstbau und keine Effekthascherei:** keine handgebauten
  komplexen Widgets (Dialoge, Menüs, Date-Picker & Co.) und kein
  zweites Designsystem neben der gewählten Komponentenbibliothek;
  keine aufwendigen Animationen, 3D-/Parallax-Effekte, Stockfotos oder
  Illustrationen. Animationen nur kurz, zweckgebunden und mit
  `prefers-reduced-motion` abschaltbar.
- **Keine Datenmigration aus Altsystemen:** die Datenbank wird leer
  gestartet; es werden keine Bestandsdaten übernommen.
- **Keine Änderungen an NATSForge selbst:** Orchestrator, Agenten,
  Monitor und Event-Schema bleiben unverändert. Umgesetzt wird nur das
  Zielprojekt `examples/web-app` (das Ticket selbst liegt unter
  `examples/web-app.md`).

## Anforderungen

### Backend (Spring Boot)

- **Stack:** Spring Boot, aktuelle stabile Version (Stand bei
  Ticket-Erstellung, 2026-12-12: **4.2.0**; zum Implementierungs-
  zeitpunkt erneut prüfen und ggf. ein neueres stabiles Patch/Minor
  verwenden), Java in einer aktuellen LTS-Version (mindestens 21),
  Build mit Maven inkl. Maven Wrapper (`mvnw`), damit kein getrennt
  installiertes Maven nötig ist. Die Version wird über den
  `spring-boot-starter-parent` in `pom.xml` fixiert.
- **Bausteine:** Spring Web (REST), Spring Data JPA für den
  ORM-Zugriff, Bean Validation (`jakarta.validation`) für die
  Eingabeprüfung — jeweils als Starter in der aktuellen Version.
- **REST-API** (JSON, Basis `/api/tasks`):
  - `GET /api/tasks` — Liste aller Aufgaben; optionaler Query-Parameter
    `status=offen|erledigt` zum Filtern und `q=<text>` zur Suche im
    Titel (Teilzeichenkette, ohne Groß-/Kleinschreibung)
  - `GET /api/tasks/{id}` — eine Aufgabe oder `404`
  - `POST /api/tasks` — anlegen; Erfolg `201` mit der neuen Aufgabe
    (inkl. `id` und Zeitstempeln)
  - `PUT /api/tasks/{id}` — `title`, `description`, `dueDate` einer
    bestehenden Aufgabe ersetzen; `404` bei unbekannter `id`
  - `PATCH /api/tasks/{id}/status` — Status auf `offen` oder `erledigt`
    setzen (Body-Feld `status`); `404` bei unbekannter `id`
  - `DELETE /api/tasks/{id}` — löschen, Erfolg `204`; `404` bei
    unbekannter `id`
- **Validierung und Fehler:** ungültige Eingaben (z. B. leerer oder zu
  langer `title`, unbekannter Status) werden mit `400` und
  maschinenlesbarer Fehlerantwort (Spring-`ProblemDetail`) abgelehnt;
  unbekannte IDs mit `404`. Die API gibt DTOs zurück, niemals die
  JPA-Entity direkt.
- **Schichtentrennung:** Controller (HTTP) → Service (Fachlogik) →
  Spring-Data-Repository (Datenbank). Keine SQL-Zeichenketten von Hand;
  ausschließlich parametrisierte JPA-Abfragen.

### Datenhaltung

- **Datenbank:** PostgreSQL, lokal per `compose.yaml` im Zielprojekt
  startbar (Container bindet nur an `127.0.0.1`, Daten in einem
  benannten Volume — überleben Container- und Backend-Neustart).
  Zugangsdaten ausschließlich über Umgebungsvariablen
  (`DB_URL`, `DB_USERNAME`, `DB_PASSWORD`) mit sicheren lokalen
  Defaults nur für die Compose-Datenbank; `.env.example` dokumentiert
  sie, die echte `.env` ist per `.gitignore` ausgeschlossen.
- **Schema:** versionierte Flyway-Migration (`V1`: Tabelle `tasks` mit
  den Spalten zu den Feldern oben); die JPA-Entity bleibt mit der
  Migration konsistent (`ddl-auto: validate` im Produktivprofil).
- **Tests:** Die Backend-Tests laufen ohne Docker gegen eine isolierte
  In-Memory-Datenbank (H2, Spring-Profil `test`, `create-drop`) — damit
  bleibt `mvn test` auch ohne laufende Datenbank deterministisch
  ausführbar. Die Persistenz über einen Prozess-Neustart wird für das
  PostgreSQL-Profil in der manuellen Abnahme der DoD geprüft (Testliste
  unten), nicht durch bestandenes Vortäuschen im In-Memory-Modus.

### Frontend (Angular)

- **Stack:** Angular, aktuelle stabile Version (Stand bei
  Ticket-Erstellung, 2026-12-12: **22.3.x**, Angular CLI 22.3.x; zum
  Implementierungszeitpunkt erneut prüfen und ggf. ein neueres
  stabiles Patch/Minor verwenden). Node.js in einer LTS-Version, die
  die von Angular 22 geforderten Engines erfüllt (bei Erstellung:
  `^22.22.3 || ^24.15.0 || >=26.0.0`). Abhängigkeiten werden mit der
  `package-lock.json` fixiert; keine Pre-Release-Versionen.
- **Struktur:** eigenständige (standalone) Komponenten, Angular Router
  mit mindestens den Routen Liste (`/`), Detail (`/tasks/:id`) sowie
  Anlegen/Bearbeiten (`/tasks/new`, `/tasks/:id/edit` — Formular darf
  für Neu und Bearbeiten wiederverwendet werden). Zugriff auf die API
  ausschließlich über einen `TaskService` auf Basis von `HttpClient`
  (URLs, Typen und Fehlerbehandlung zentral dort).
- **Funktionen:** Aufgabenliste mit Lade- und Leerzustand („Noch keine
  Aufgaben“), Status-Filter und Titelsuche, Detailansicht, Formular zum
  Anlegen und Bearbeiten mit Eingabeprüfung (Titel ist Pflicht —
  dieselben Grenzen wie im Backend), „Erledigt/Offen“-Umschalter in
  Liste und Detail, Löschen mit Rückfrage. Nach jeder Änderung wird die
  Anzeige aus den API-Daten aktualisiert (kein optimistic UI nötig).
- **Fehlerzustände:** Server- oder Netzwerkfehler werden als Hinweis in
  der Oberfläche gezeigt (kein weißer Bildschirm, keine unbearbeiteten
  Konsolenfehler als „Behandlung“); Validierungsfehler des Backends
  werden an den betroffenen Feldern angezeigt.
- **Oberfläche:** deutsche Beschriftungen; Status nicht nur über Farbe
  erkennbar (Textlabel). Responsives Layout ohne horizontales Scrollen
  auf schmalen Bildschirmen, ausreichende Touch-Ziele (mind. 44 px),
  sichtbarer Fokus bei Tastaturbedienung. Die verbindlichen
  Qualitätskriterien für eine professionelle UI stehen im folgenden
  Abschnitt und sind Teil der Definition of Done.

#### Professionelle UI — verbindliche Qualitätskriterien

Die UI gilt nur dann als fertig, wenn alle Kriterien unten erfüllt
sind; „funktioniert und sieht ordentlich aus“ reicht nicht.

- **Konsistentes Designsystem statt Einzelstyles:** eine zentrale
  Theme-/Token-Datei (z. B. `frontend/src/styles.scss`) definiert
  genau eine Primärfarbe, neutrale Flächen/Textfarben und die
  semantischen Farben für Erfolg, Warnung und Fehler. Typografie
  (Schriftart, Größen-/Gewichts-Skala), Abstände (durchgängig im
  4-/8-Punkte-Raster), Eckenradien und Schattenhöhen werden aus diesen
  Tokens abgeleitet — keine wild verstreuten Hex-Werte, Pixel-Werte
  oder Inline-Styles in Komponenten. Flächiges, ruhiges Layout mit
  klarer Hierarchie (App-Kopfbereich mit Titel, Inhalt begrenzter
  Breite, eine klar erkennbare Primäraktion pro Ansicht).
- **Etablierte Komponenten statt Eigenbau:** verwendet wird eine zum
  gewählten Angular-Release passende, stabile Komponentenbibliothek —
  vorzugsweise **Angular Material** in der zur Angular-Version
  kompatiblen Version (ebenfalls fixiert, keine Pre-Releases). Toolbar,
  Karten/Listen, Chips für den Status, Formularfelder, Buttons,
  Dialog (Löschen) und Snackbar (Erfolgs-/Fehlermeldung) kommen aus
  dieser Bibliothek; Icons ausschließlich aus deren Icon-Set (z. B.
  Material Icons) — keine Emojis als UI-Symbole. Primäraktionen als
  Primary-Button, Löschen als destruktive Aktion optisch klar davon
  abgehoben, Icon-Buttons immer mit Beschriftung für Screenreader.
- **Vollständige Zustände, überall:** Jede datengetriebene Ansicht hat
  einen Ladezustand (Spinner/Skeleton, Bedienelemente währenddessen
  deaktiviert, kein Doppel-Absenden von Formularen), einen
  Leerzustand mit erklärendem Text und direkter Handlungsaufforderung
  (z. B. Button „Aufgabe anlegen“), einen Fehlerzustand mit
  verständlicher Meldung und „Erneut versuchen“-Aktion sowie eine
  Erfolgsrückmeldung (Snackbar) nach Anlegen, Bearbeiten, Statuswechsel
  und Löschen. Nach Fehlern bleibt die Eingabe im Formular erhalten.
- **Formulare wie bei professionellen Produkten:** sichtbare Labels
  (Platzhaltertexte ersetzen keine Labels), Pflichtfelder sind
  markiert, Hinweise zu erlaubten Werten stehen am Feld, Validierung
  greift bei Verlassen des Feldes und beim Absenden, Fehlermeldungen
  stehen direkt am betroffenen Feld in klarer Sprache. Serverfehler
  (`400`/`404`/Netzwerk) werden verständlich angezeigt, der Fokus
  springt auf das erste fehlerhafte Feld. Absenden per Enter ist
  möglich; Abbrechen fragt nur dann nach, wenn der Nutzer Eingaben
  geändert hat — ohne Änderungen wird direkt abgebrochen.
- **Barrierefreiheit als Abnahmekriterium (Ziel: WCAG 2.2 AA):**
  durchgängig per Tastatur bedienbar (Liste, Filter, Formulare,
  Dialoge), sichtbarer Fokusindikator auf jedem interaktiven Element,
  Fokusführung nach Dialogschließen (zurück zur auslösenden Aktion),
  semantisches HTML (`header/main/nav`, Überschriftenhierarchie),
  `aria-label` an allen Icon-Buttons, Status nie nur über Farbe
  (immer zusätzlich Textlabel/Icon). Kontrast der Textfarben mind.
  4,5:1, von großen Schriften und UI-Elementen mind. 3:1.
  `prefers-reduced-motion` schaltet Animationen ab, `prefers-color-
  scheme` erhält eine gleichwertig kontrastreiche Dark-Variante des
  Themes (Standard selbstverständlich das helle Farbschema).
- **Responsiv und verlässlich auf allen Geräten:** Mobile-first
  Layout; geprüft wird bei ca. 360 px (schmales Smartphone), 768 px
  (Tablet) und 1280 px (Desktop) — kein horizontales Scrollen,
  Touch-Ziele mind. 44×44 px, Aufgabenliste wechselt auf kleinen
  Bildschirmen von der Tabellen- in eine gut lesbare Karten-/Zeilen-
  darstellung. Keine sichtbaren Layout-Sprünge beim Nachladen von
  Daten; die App soll auch bei langsamer Verbindung bedienbar bleiben.
- **Professionelle Sprache und Datenanzeige:** durchgängig deutsche,
  einheitliche Terminologie (z. B. immer „Aufgabe“, „Erledigt“,
  „Fällig am“), keine Debug-Ausgaben, keine Platzhaltertexte
  (kein „Lorem ipsum“, kein „Test123“), Datums- und Zeitangaben in
  `de-DE`-Formatierung, Statuslabels freundlich statt technisch
  (`offen`/`erledigt` aus der API werden nicht roh angezeigt).
  Fehlertexte sagen, was passiert ist und wie es weitergeht
  („Aufgabe konnte nicht geladen werden. Bitte erneut versuchen.“).

- **Entwicklung/Build:** Das Frontend wird im Entwicklungsmodus über
  den Angular-Dev-Server (Port 4200, Standard) gestartet und ruft die
  API über eine Proxy-Konfiguration (`proxy.conf.json` → Backend auf
  `127.0.0.1:8080`) auf — keine hartcodierte Backend-Adresse im Code.
  `npm run build` erzeugt einen eigenständigen Produktions-Build unter
  `frontend/dist/`; das Einbetten dieses Builds in das Backend ist
  nicht Teil dieses Tickets (siehe Nicht-Ziele).

### Zielstruktur

```text
examples/web-app/
  pom.xml                  Spring Boot 4.2.x (Parent), Java LTS, mvnw-Wrapper
  mvnw / .mvn/             Maven Wrapper (Gate startet ./mvnw)
  compose.yaml             PostgreSQL nur für 127.0.0.1, benanntes Volume
  factory.toml             Gate-/Tester-Vertrag (siehe unten)
  .gitignore               target/, node_modules/, dist/, .env
  .env.example             DB_URL / DB_USERNAME / DB_PASSWORD (Beispielwerte)
  README.md                Voraussetzungen, Start, Tests, Umgebungsvariablen
  src/
    main/java/.../webapp/  Application, Controller, Service, Repository,
                           Entity, DTOs, Exception-Handler
    main/resources/        application.yml (PostgreSQL),
                           application-test.yml (H2),
                           db/migration/V1__create_tasks.sql (Flyway)
    test/java/.../webapp/  Backend-Tests (Tester-Agent)
  frontend/
    package.json / package-lock.json
    angular.json
    proxy.conf.json
    src/app/               Routen, Komponenten, TaskService
    src/styles.scss        Zentrales Theme / Design-Tokens (Material)
    src/**/*.spec.ts       Frontend-Tests (Tester-Agent)
```

### Technische Hinweise

- **Versionen:** „Aktuell“ heißt: neueste stabile Version zum
  Implementierungszeitpunkt. Bei der Erstellung dieses Tickets waren
  das Spring Boot 4.2.0 und Angular 22.3.x (CLI 22.3.1). Vor dem Build
  ist zu prüfen, ob ein neueres stabiles Patch/Minor verfügbar ist und
  dieses zu verwenden; Release Candidates, Milestones, Snapshots o. Ä.
  sind ausgeschlossen. Die gewählten Versionen stehen danach fix in
  `pom.xml` bzw. `package-lock.json` und werden in der `README.md` des
  Zielprojekts dokumentiert.
- **Voraussetzungen auf dem Host:** JDK (aktuelle LTS, mind. 21),
  Node.js (LTS gemäß Angular-Engines oben) und Docker mit Compose v2
  für die Datenbank. Maven wird über den Wrapper mitgeliefert
  (`./mvnw`), npm kommt mit Node.js. Fehlt ein Werkzeug, muss der Lauf
  im Preflight abbrechen statt stillschweigend auszuweichen.
- **`factory.toml`** im Zielprojekt (Gate-/Tester-Vertrag, wird nach
  dem Scaffold durch den Operator angepasst):
  - `[gate].command = ["./mvnw", "test"]`, `green_exit_codes = [0]`
    (Backend-Tests sind der Gate-Lauf; Frontend-Tests und -Build sind
    Teil der DoD — nicht grün heißt nicht fertig, auch wenn das Gate
    grün ist).
  - `[tester].write_roots = ["src/test", "frontend/src"]` — der Tester
    schreibt Backend-Tests unter `src/test` und Frontend-Specs unter
    `frontend/src`; alles Übrige bleibt für ihn gesperrt.
- **Reihenfolge:** Tests zuerst (Tester-Agent), dann die
  Implementierung (Builder-Agent). Tests decken mindestens ab:
  Backend — Anlegen/Listen/Detail mit MockMvc gegen die API,
  Validierung (`400` bei leerem Titel), `404` bei unbekannter ID,
  Statuswechsel, Löschen, Filter/Suche, Repository-Persistenz
  (schreiben, Kontext/Datenbank „neu“ lesen, Datensatz samt Feldern
  wiederfinden); Frontend — `TaskService` gegen ein gemocktes HTTP-
  Backend (korrekte URLs/Methoden, Fehlerweitergabe) und eine
  Komponenten-Sicht (Liste lädt, Leerzustand, Fehlerzustand).
- **Kein Shell-Glück:** Start- und Testbefehle werden in der
  `README.md` des Zielprojekts exakt und ohne Shell-Tricks dokumentiert
  (`docker compose up -d`, `./mvnw spring-boot:run`,
  `npm --prefix frontend start`, `./mvnw test`,
  `npm --prefix frontend test`, `npm --prefix frontend run build`).

## Definition of Done (DoD)

Die Arbeit ist erst abgeschlossen, wenn **alle** Punkte erfüllt sind:

- [ ] **Versionen aktuell und fixiert:** `pom.xml` nutzt Spring Boot
      4.2.x oder ein neueres stabiles Patch/Minor mit Java (LTS,
      mind. 21) und Maven Wrapper; `frontend/package.json` nutzt
      Angular 22.3.x oder ein neueres stabiles Patch/Minor mit Node.js
      LTS gemäß den Angular-Engines. Keine RC-/Milestone-/Snapshot-
      Versionen; die gewählten Versionen sind in `README.md`
      dokumentiert.
- [ ] **Backend-Tests grün:** `./mvnw test` endet mit Exit 0 —
      inklusive API-Tests (CRUD, `400`/`404`, Filter/Suche) und eines
      Persistenz-Tests, der einen geschriebenen Datensatz nach
      „Neustart“ des Datenkontexts mit allen Feldern wiederfindet.
- [ ] **Frontend-Tests und -Build grün:** `npm --prefix frontend test`
      endet mit Exit 0 und `npm --prefix frontend run build` erzeugt
      `frontend/dist/` ohne Fehler.
- [ ] **Datenhaltung nachweislich persistent:** Mit `docker compose`
      gestarteter PostgreSQL, Backend gestartet, per UI eine Aufgabe
      angelegt, Backend gestoppt und neu gestartet — die Aufgabe ist
      unverändert in der Liste vorhanden (nicht nur im Test-Profil/H2
      gezeigt).
- [ ] **API vollständig:** Alle sechs Endpunkte (`GET` Liste mit
      `status`/`q`, `GET` Detail, `POST`, `PUT`, `PATCH .../status`,
      `DELETE`) verhalten sich wie unter „Backend“ beschrieben,
      inklusive `201`/`204`, `400` bei ungültigen Eingaben und `404`
      bei unbekannten IDs; Antworten sind DTOs ohne Entity-Interna.
- [ ] **UI vollständig bedienbar:** Liste (mit Filter, Suche, Lade-,
      Leer- und Fehlerzustand), Detailansicht, Anlegen/Bearbeiten mit
      Validierung, Statuswechsel und Löschen mit Rückfrage funktionieren
      im Browser gegen die laufende API; deutsche Beschriftungen,
      Status als Text, responsives Layout ohne horizontales Scrollen.
- [ ] **Professionelle UI abgenommen:** Alle Kriterien aus
      „Professionelle UI — verbindliche Qualitätskriterien“ sind erfüllt
      und in einer kurzen Abnahme-Checkliste in der `README.md` des
      Zielprojekts dokumentiert: einheitliches Designsystem aus
      zentralen Tokens (keine verstreuten Inline-Styles/Hex-Werte),
      konsistente Material-Komponenten (keine Emojis als Icons),
      vollständige Lade-/Leer-/Fehler-/Erfolgszustände mit
      Wiederhol-Aktion und Snackbar-Rückmeldung, Formular-UX mit
      Feldfehlern und Fokussprung, WCAG-2.2-AA-orientierte
      Barrierefreiheit (Tastaturführung komplett, sichtbarer Fokus,
      `aria-label`s, Kontraste 4,5:1 / 3:1, `prefers-reduced-motion`,
      Dark-Variante per Systemvorgabe), geprüfte Darstellung bei
      360/768/1280 px ohne horizontales Scrollen, deutsche
      `de-DE`-Datumsformate und keine Platzhalter-/Debug-Texte. Die
      Prüfung umfasst einen kompletten Arbeitszyklus nur mit der
      Tastatur und einen bei getrenntem Backend (Fehlerzustand mit
      „Erneut versuchen“).
- [ ] **Startanleitung ehrlich:** Die `README.md` im Zielprojekt führt
      von leerer Datenbank bis zur benutzbaren App (Compose, Backend,
      Frontend, Umgebungsvariablen, alle Test-/Build-Befehle) — die
      Anleitung wurde Schritt für Schritt nachweislich ausgeführt.
- [ ] **Gate und Review bestanden:** Der NATSForge-Lauf mit diesem
      Ticket endet mit Gate `passed` und Review `passed`; der
      versiegelte Stand enthält keine Änderungen außerhalb von
      `examples/web-app/` und keine Secrets (`.env` und Build-Artefakte
      wie `target/`, `node_modules/`, `dist/` sind per `.gitignore`
      ausgeschlossen).
- [ ] **Nur die Ziele umgesetzt:** Keine der unter „Nicht-Ziele“
      genannten Funktionen (Auth, Deployment, Echtzeit, Uploads,
      i18n usw.) und keine Änderungen an Orchestrator, Agenten, Monitor
      oder Event-Schema wurden eingeführt.
