# Space Invaders V2: Anspruchsvolle Grafik und aufgewertetes Gameplay

## Beschreibung

Das bestehende spielbare Space Invaders in `examples/invaders-go`
(Server-autoritative Go-Engine `internal/game`, WebSocket-Server
`internal/server`, statische Web-Assets unter `web/`) soll um eine
deutlich anspruchsvollere Darstellung und erweiterte Spielmechaniken
aufgewertet werden.

Arbeite direkt im Zielprojekt `examples/invaders-go`. Behalte die
bestehende Architektur bei: Die Go-Engine bleibt die einzige
Wahrheitsquelle für Spiellogik, Punkte, Leben und Wellen; der Browser
rendert nur den vom Server gesendeten Zustand.

## Ziele

- Das Spiel ist im Browser flüssig und anschaulich spielbar
- Die Grafik wirkt deutlich hochwertiger als farbige Rechtecke auf
  Spielfeldzellen (Aliens mit erkennbaren Sprites und Animation,
  Explosionen, Partikel, Sternenhimmel)
- Die klassischen Mechaniken (Formation, Schüsse, Punkte, Leben,
  Wellen, Game Over) bleiben erhalten und werden sinnvoll erweitert
- Die bestehenden Go-Tests bleiben grün; neue Mechaniken bekommen
  eigene Tests

## Anforderungen

### Darstellung (Client)

- Das Spielfeld wird im Browser auf einem `<canvas>` gerendert und mit
  `requestAnimationFrame` animiert; der Server sendet den Spielzustand
  weiterhin periodisch (Stream über WebSocket), aber als Daten
  (JSON-Snapshot), nicht als vorgefertigtes HTML pro Tick
- Aliens werden als erkennbare Sprites gerendert (drei Alien-Typen je
  nach Reihe, mit Bein-Animationsframes passend zum Formationsschritt)
- Effekte clientseitig: Explosion beim Aliens-Treffer, Partikel für
  Bunker-Schäden, Treffer-Meldung mit Punktzahl, Bildschirmbeben beim
  Lebensverlust, Sternhimmel im Hintergrund, Glow auf Schüssen
- Zwischen zwei Server-Snapshots wird weich interpoliert, damit die
  Bewegung auch bei 20-Hz-Server-Ticks flüssig wirkt
- HUD (Score, Lives, Wave) und Game-Over-Overlay bleiben vorhanden;
  der Restart-Button funktioniert weiterhin
- Steuerung bleibt: Pfeiltasten oder A/D zum Bewegen, Leertaste zum
  Schießen, R oder Button für Neustart; die Eingabe geht weiterhin über
  den WebSocket an die Engine
- Mobile Darstellung: Das Spielfeld skaliert responsiv, ohne
  horizontales Scrollen

### Gameplay (Engine, `internal/game`)

- Wellen-Skalierung: Mit jeder Welle bewegt sich die Formation
  schneller, die Aliens schießen häufiger und es dürfen mehr
  Alien-Bomben gleichzeitig unterwegs sein
- Bonus-UFO: Gelegentlich überquert ein UFO den oberen Spielfeldrand
  und kann für Bonuspunkte abgeschossen werden
- Zerstörbare Bunker: Vier Bunker schützen das Schiff; sie zerstören
  sich stückweise durch Treffer von oben und unten
- Power-up: Abgeschossene Aliens hinterlassen gelegentlich ein
  fallendes Power-up, das dem Spieler zeitweise Rapid Fire gibt
- Die Engine bleibt rein und deterministisch: keine I/O, kein Lesen
  einer Uhr, Zufall nur über den injizierten `Rand` (bestehendes
  Muster), explizites `Step(dt)` wie bisher

### Architektur und Umfang

- Einstiegspunkt bleibt `cmd/server` (Befehl `go run ./cmd/server` vom
  Verzeichnis `examples/invaders-go`), Listen-Adresse weiter über
  `-addr`-Flag und `PORT`-Variable, Default `:8080`
- Statische Assets bleiben eingebettet (`web.Static()` /
  `web.Templates()`); keine externen CDN-Abhängigkeiten für das
  Spielen nötig (HTMX darf für die Eingabe-Weiterleitung bleiben oder
  durch direktes JavaScript ersetzt werden)
- Keine neuen externen Go-Abhängigkeiten neben der bereits verwendeten
  WebSocket-Bibliothek
- Bestehende Tests (`game_test.go`, `combat_test.go`,
  `formation_test.go`, `lifecycle_test.go`, `server_test.go`) bleiben
  semantisch gültig; passe sie nur an neue Schnittstellen an

## Technische Hinweise

- Backend in Go, Engine in `internal/game` mit `Config`,
  `DefaultConfig()`, `New(rnd, cfg)`, `Apply(Action)`, `Step(dt)` und
  View-Accessoren wie bisher
- Server in `internal/server` (`New(logger)`, WebSocket-Session mit
  Tick-Schleife); der JSON-Snapshot ersetzt das HTML-Frame-Rendering
- Frontend-Assets unter `web/static/` und Templates unter
  `web/templates/`; das Canvas-Rendering als eigenes JavaScript-Modul
  unter `web/static/`
- Tests zuerst schreiben (Tester-Agent), dann Builder-Code, der die
  Tests erfüllt; Gate ist `go test ./...` im Zielprojekt

## Akzeptanzkriterien

- `go test ./...` in `examples/invaders-go` ist grün, inklusive neuer
  Tests für Wellen-Skalierung, UFO, Bunker und Power-up
- `go run ./cmd/server` startet das Spiel; im Browser bei
  http://localhost:8080 ist es vollständig spielbar
- Aliens, Schiff, Schüsse und Bomben sind als Sprites erkennbar,
  Explosionen und Partikel sind sichtbar, die Bewegung wirkt durch
  Interpolation flüssig
- Wellen werden mit jeder Runde schwerer; UFO, Bunker und Rapid-Fire-
  Power-up sind im Spiel erlebbar
- Game Over und Restart funktionieren; Score, Lives und Wave werden
  korrekt angezeigt
- Gate und Reviewer bestehen
