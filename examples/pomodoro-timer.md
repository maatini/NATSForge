# Pomodoro-Timer mit Python + HTMX erstellen

## Beschreibung

Erstelle eine kleine, nett designte Pomodoro-Timer-Web-App als
Beispiel-Projekt in `examples/target-pomodoro` (dort liegen nur
`.gitignore` und `pytest.ini`; es gibt kein `factory.toml`, deshalb gilt
der Python-pytest-Standard der Fabrik).

Die App läuft komplett lokal: Das Backend (Python, FastAPI + Jinja2)
hält den Timer-Zustand im Speicher, der Browser zeigt ein Fragment, das
per HTMX jede Sekunde vom Server aktualisiert wird. Kein Build-Step,
kein npm, keine Datenbank, keine Accounts.

## Ziele

- Eine ruhige, ansprechend designte Timer-Seite im Browser
- Verlässlicher Fokus-/Pausen-Zyklus (25/5, lange Pause nach 4 Runden)
- Klare, testbare Trennung: reine Timer-Logik ohne Uhr-/I/O-Zugriff,
  dünne HTTP-Schicht darauf
- Tests zuerst schreiben (Tester-Agent), dann Builder-Code

## Anforderungen

### Timer-Logik (`pomodoro/timer.py`)

- Reine Zustandsmaschine ohne echtes Uhrlesen: Jede Methode bekommt die
  aktuelle Zeit als Parameter (`now`, monoton, in Sekunden). Dadurch
  sind alle Tests deterministisch und ohne Sleeps möglich.
- Phasen: `focus`, `short_break`, `long_break`.
- Presets (nur bei laufendem Timer im Leerlauf wirksam, sonst
  ignoriert; unbekannter Preset-Name ändert nichts):
  - `classic`: 25 Min Fokus, 5 Min kurze Pause, 15 Min lange Pause
  - `deep`: 50 / 10 / 20
  - `mini`: 5 / 1 / 3
- Ablauf:
  - Start startet oder setzt eine pausierte Phase fort; Pause friert die
    Restzeit ein.
  - Erreicht die Restzeit null, schließt die Phase ab und die nächste
    Phase steht bereit (läuft **nicht** automatisch an). Pro `tick`
    höchstens ein Phasenwechsel, auch nach langem Leerlauf.
  - Nach jeder abgeschlossenen Fokus-Phase: `completed` +1 und
    Historien-Eintrag. Nach der 4. Fokus-Phase folgt die lange Pause,
    danach beginnt Runde 1; nach einer kurzen Pause folgt die nächste
    Fokus-Runde (Zähler 1–4).
  - Skip wechselt sofort zur nächsten Phase (Leerlauf, volle Dauer),
    zählt aber nicht als abgeschlossen und schreibt keine Historie.
  - Reset geht auf Fokus-Phase, Runde 1, Leerlauf zurück; `completed`
    und Historie bleiben erhalten.
- Restzeit im Leerlauf ist die volle Dauer der aktuellen Phase.

### HTTP-Schicht (`pomodoro/app.py`)

- `create_app()`-Fabrik mit eigener Timer-Instanz und injizierbarer Uhr
  (Parameter, Default: `time.monotonic`) — Tests erzeugen isolierte
  Apps und steuern die Zeit.
- Routen:
  - `GET /` — vollständige Seite mit dem Timer-Fragment
  - `GET /timer` — nur das Fragment
  - `POST /timer/start`, `POST /timer/pause`, `POST /timer/reset`,
    `POST /timer/skip` — liefern das aktualisierte Fragment zurück
  - `POST /timer/preset` — Formularfeld `preset=classic|deep|mini`,
    liefert das aktualisierte Fragment zurück
- Das Fragment hat genau einen Wurzelknoten `<main id="timer">` mit den
  Datenattributen `data-phase` (`focus|short_break|long_break`),
  `data-running` (`true|false`), `data-remaining` (Restsekunden als
  ganze Zahl), `data-round` (1–4), `data-completed` (Anzahl) und
  `data-progress` (Anteil der verstrichenen Phase, 0–1).
- Der Wurzelknoten pollt per HTMX jede Sekunde (`hx-get="/timer"`,
  `hx-trigger="every 1s"`, `hx-swap="outerHTML"`); alle Buttons posten
  auf dieselbe Wurzel. Server-autoritative Anzeige wie beim Monitor.
- Vor jeder Anzeige wird der Timer mit der aktuellen Zeit fortgeschaltet
  (`tick`), damit Ablauf ohne Client-Logik sichtbar wird.
- Statische Dateien unter `/static`, Templates mit Jinja2.
- `python -m pomodoro` startet die App (uvicorn) auf `127.0.0.1`,
  Port aus `PORT` (Default 8000).

### Oberfläche und Design

- Deutsche Beschriftungen: „Fokus", „Kurze Pause", „Lange Pause",
  Buttons Start/Pause, Zurücksetzen, Überspringen, Presets
  Klassik/Tief/Kurz. Phasenstatus als Text, nicht nur über Farbe.
- Layout: zentrierte Karte (max. ca. 26 rem breit), großzügige
  Abstände, weiche Schatten, abgerundete Ecken. Die Zeit wird groß
  (`MM:SS`) mit `font-variant-numeric: tabular-nums` angezeigt.
- Fortschrittsring: SVG-Kreis um die Zeitanzeige, dessen Füllstand dem
  Phasenfortschritt entspricht.
- Phasenfarben über eine CSS-Variable `--accent`, gesteuert vom
  `data-phase`-Attribut: Fokus warmes Tomatenrot, kurze Pause grün,
  lange Pause blau. Hintergrund und Karte bleiben dezent.
- Steuerelemente: ein primärer Button in der Akzentfarbe, übrige als
  ruhige Sekundär-Buttons; Presets als Chips mit `aria-pressed`.
  Touch-Ziele mindestens 44 px.
- Unter der Steuerung eine kurze Historie der abgeschlossenen
  Fokus-Sitzungen (z. B. „25 Min Fokus · 14:32"), höchstens 10
  Einträge, mit leerem Zustand („Noch keine abgeschlossenen
  Sitzungen").
- Responsiv: Auf schmalen Bildschirmen volle Breite mit Rand, kein
  horizontales Scrollen.
- `prefers-color-scheme: dark` mit dunkler Variante aller Variablen;
  `prefers-reduced-motion` schaltet Übergänge ab.
- Kleines Inline-Skript: `document.title` zeigt die verbleibende Zeit
  (z. B. „24:59 · Pomodoro"), damit der Tab auch ohne Blick auf die
  Seite informiert.
- HTMX wird per CDN-Skripttag geladen (gepinnte Version); das eigene
  CSS ist handgeschrieben in `pomodoro/static/app.css`. Keine weiteren
  Frameworks, kein Tailwind, kein Build-Step.

### Zielstruktur

```text
examples/target-pomodoro/
  pytest.ini            (vorhanden)
  .gitignore            (vorhanden)
  requirements.txt      (fastapi, uvicorn, jinja2; pytest, httpx für Tests)
  pomodoro/
    __init__.py
    timer.py            reine Zustandsmaschine, Uhr injiziert
    app.py              create_app(), Routen, Templates
    __main__.py         uvicorn-Start auf 127.0.0.1, PORT-Env (Default 8000)
    templates/index.html
    templates/partials/timer.html
    static/app.css
  tests/test_timer.py
  tests/test_app.py
```

Für den Gate-Lauf genügt die Fabrik-venv (fastapi, uvicorn, jinja2,
httpx und pytest sind dort vorhanden); `requirements.txt` dokumentiert
die Abhängigkeiten für einen eigenständigen Start.

### Umfang / Nicht-Ziele

- Keine Persistenz: Zustand und Historie leben nur im Speicher des
  Prozesses (Single-User, localhost).
- Keine benutzerdefinierten Dauern über die drei Presets hinaus.
- Kein Sound, keine Browser-Benachrichtigungen, kein Auto-Start der
  nächsten Phase in v1.

## Technische Hinweise

- Backend Python 3.11 mit FastAPI + Jinja2, Frontend HTMX-Fragmente
  (Server-autoritativ, Polling wie im Monitor).
- Die Timer-Kernlogik liest niemals selbst die Uhr und macht kein I/O;
  die HTTP-Schicht übergibt `now` — gleiches Muster wie die
  deterministische Go-Engine im Invaders-Beispiel.
- Tests zuerst schreiben (Tester-Agent), dann Builder-Code, der die
  Tests erfüllt; Gate ist der Python-pytest-Standard im Zielprojekt
  (`python -m pytest -q`, grün nur Exit 0).

## Akzeptanzkriterien

- Die Testsuite ist grün, inklusive Timer-Unit-Tests mit injizierter
  Zeit (Phasenwechsel, Pause/Fortsetzen, Skip ohne Zählung, lange
  Pause nach 4 Runden, Preset-Dauern, Historie) und HTTP-Tests über
  `TestClient` (Seite, Fragment mit Datenattributen, Start/Pause/
  Reset/Skip/Preset) — ohne echte Wartezeiten.
- `python -m pomodoro` startet die App aus `examples/target-pomodoro`;
  bei http://127.0.0.1:8000 ist ein vollständiger Zyklus per Klick
  bedienbar: Start/Pause, Reset, Skip und Presetwechsel greifen, die
  Anzeige aktualisiert sich jede Sekunde.
- Nach vier Fokus-Phasen folgt die lange Pause; Rundenzähler,
  abgeschlossen-Zähler und Historie stimmen.
- Das Design ist responsiv (Desktop und Mobil ohne horizontales
  Scrollen), mit Phasenfarben, Fortschrittsring, Dark-Mode-Variante
  und reduzierter Bewegung; der Browser-Titel zeigt die Restzeit.
- Gate und Reviewer bestehen.
