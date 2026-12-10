# Ticket: Reversi (Python + HTMX)

Baue in diesem Projekt ein vollständiges Reversi (Othello) für zwei Personen am selben Gerät. Backend: Python mit FastAPI. Frontend: serverseitig gerenderte HTML-Fragmente, die HTMX austauscht. Die Spiellogik läuft ausschließlich in Python; im Browser gibt es kein eigenes Spiel-JavaScript.

## Spielregeln

- Brett: 8×8. Zeilen `0`–`7` von oben, Spalten `0`–`7` von links. `(0,0)` ist a8, `(7,7)` ist h1.
- Startaufstellung: Schwarz auf `(3,3)` (d5) und `(4,4)` (e4), Weiß auf `(4,3)` (d4) und `(3,4)` (e5). Schwarz beginnt.
- Ein Zug ist legal, wenn das Feld leer ist und in mindestens einer der acht Richtungen (horizontal, vertikal, diagonal) eine ununterbrochene Kette gegnerischer Steine liegt, die auf einen eigenen Stein trifft.
- Ein Zug dreht alle so eingeschlossenen gegnerischen Steine um. Danach ist der Gegner am Zug.
- Hat der Gegner keinen legalen Zug, setzt derselbe Spieler erneut. Hat auch er keinen legalen Zug oder ist das Brett voll, ist das Spiel beendet.
- Ergebnis: mehr Steine gewinnen. Bei gleicher Steinzahl endet das Spiel unentschieden.

## Architektur

- `reversi/game.py`: reine Spiellogik ohne FastAPI-, Jinja- oder HTTP-Importe. Brett als `list[list[str | None]]` mit `"B"`, `"W"` oder `None`.
- `reversi/app.py`: FastAPI-App, Routen, In-Memory-Spielspeicher, Jinja2-Templates.
- `reversi/templates/index.html`: vollständige Seite mit HTMX-Script (CDN, Version pinnen).
- `reversi/templates/_game.html`: Fragment für das Spielbrett.
- `reversi/static/style.css`: Brett, Steine und Zug-Hinweise; über `StaticFiles` unter `/static` ausgeliefert.
- `README.md`: kurze Startanleitung (`uvicorn reversi.app:app --reload`).
- Kein persistenter Speicher: Spiele liegen in einem Dict im Prozess und sind nach einem Neustart weg. Kein Login, kein Netzwerk-Spiel, keine KI.

## HTTP-Vertrag

- `GET /` liefert die vollständige Seite (Titel „Reversi“) mit einem Button „Neues Spiel“.
- `POST /games` legt ein neues Spiel an und liefert nur das Fragment `_game.html` mit HTTP 200.
- `POST /games/{game_id}/moves` nimmt den Query-Parameter `cell` im Format `"row,col"` entgegen und liefert nur das Fragment mit HTTP 200.
  - Legal: Brett aktualisiert, Zugwechsel oder Pass, keine Fehlermeldung.
  - Illegal oder unlesbares `cell`: HTTP 200, Brett unverändert, Fragment enthält ein Element `id="error"` mit „Ungültiger Zug“.
  - Unbekannte `game_id`: HTTP 404.
- Das Fragment hat die Wurzel `<div id="game" …>` mit diesen Attributen:
  - `data-game-id`: ID des Spiels,
  - `data-black` / `data-white`: aktuelle Steinzahlen,
  - `data-turn`: `B` oder `W`,
  - `data-finished`: `true` oder `false`.
- Das Fragment enthält genau 64 Elemente mit `data-cell="row,col"`. Legale Ziele des aktuellen Spielers sind aktivierte Buttons mit `hx-post="/games/{game_id}/moves?cell=row,col"` und `hx-target="#game"`; alle anderen Felder sind deaktivierte Buttons.
- Status in `<p id="status">`:
  - „Schwarz am Zug“ / „Weiß am Zug“,
  - nach einem Pass: „<Spieler> hat keine Züge – <anderer Spieler> ist erneut am Zug“,
  - am Ende: „Spiel beendet: Schwarz gewinnt A:B“, „Spiel beendet: Weiß gewinnt A:B“ oder „Spiel beendet: Unentschieden A:B“.
- Der Button „Neues Spiel“ im Fragment postet auf `/games` und ersetzt `#game` per `hx-swap="outerHTML"`.
- Die Steine haben sichtbare CSS-Klassen `disc-black` und `disc-white`; leere Felder `empty`, legale Ziele zusätzlich `legal`.

## Tests

Schreibe zuerst die Tests unter `tests/`. Sie müssen ohne Netzwerk, ohne Sleeps und deterministisch laufen.

`tests/test_game.py` mindestens:

- Startaufstellung: 2 schwarze, 2 weiße Steine, Schwarz am Zug.
- Legale Züge für Schwarz: genau `{(2,4), (3,5), (4,2), (5,3)}`.
- Zug `(5,3)` (d3) dreht `(4,3)` (d4) um; danach 4:1 für Schwarz und Weiß am Zug.
- Ein illegaler Zug verändert das Brett nicht und wird als Fehler gemeldet.
- Ein Pass wird automatisch ausgelöst, wenn der Gegner keinen legalen Zug hat.
- Zwei aufeinanderfolgende Pässe bzw. volles Brett beenden das Spiel.
- Ergebnisberechnung: Sieg für Schwarz, Sieg für Weiß und Unentschieden.

`tests/test_app.py` mindestens:

- `GET /` liefert 200 und enthält „Reversi“ und „Neues Spiel“.
- `POST /games` liefert 200, eine `data-game-id`, 64 `data-cell`-Elemente und den Status „Schwarz am Zug“.
- Ein legaler Zug über `POST /games/{game_id}/moves?cell=5,3` liefert `data-black="4"`, `data-white="1"`, `data-turn="W"` und den Status „Weiß am Zug“.
- Ein illegaler Zug liefert 200, `id="error"` mit „Ungültiger Zug“ und unveränderte Steinzahlen.
- Eine unbekannte `game_id` liefert 404.
- `POST /games` nach einem laufenden Spiel liefert wieder die Startaufstellung 2:2.

Nutze `fastapi.testclient.TestClient`. Die benötigten Pakete (FastAPI, Jinja2, httpx, pytest) sind vorhanden; füge keine neuen Laufzeitabhängigkeiten hinzu.

## Akzeptanzkriterien

- `python -m pytest -q` läuft im Projekt-Root grün.
- `uvicorn reversi.app:app --reload` startet die App; ein vollständiges Spiel ist im Browser spielbar: Züge drehen Steine, illegale Züge zeigen die Fehlermeldung, Pässe laufen automatisch, das Ende zeigt das Ergebnis.
- Die Regeln sind vollständig in `reversi/game.py`; `reversi/app.py` enthält nur HTTP- und Template-Logik.
- Keine Datei außerhalb dieses Zielprojekts ändern. Tests liegen ausschließlich unter `tests/`.
