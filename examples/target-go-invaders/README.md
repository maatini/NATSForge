# Space Invaders (Go + HTMX)

Ein klassisches Space Invaders als Beispielprojekt: Die komplette Simulation
läuft serverseitig in Go, der Browser rendert ausschließlich HTML-Fragmente, die
[HTMX](https://htmx.org/) alle 50 ms nachlädt. Es gibt keine externen
Go-Abhängigkeiten und kein clientseitiges Gameplay.

## Schnellstart

```sh
go run ./cmd/invaders
```

Danach <http://localhost:8080> im Browser öffnen. Anderer Port:

```sh
go run ./cmd/invaders -addr :9000
```

## Steuerung

| Taste                 | Aktion            |
| --------------------- | ----------------- |
| `←` / `A`             | nach links        |
| `→` / `D`             | nach rechts       |
| `Leertaste` / `↑` / `W` | schießen        |

Nach `Game Over` oder einem Sieg startet der Button **Neustart** eine neue
Runde.

## Architektur

```
cmd/invaders/main.go              Prozess-Start, Flags, HTTP-Server
internal/game/game.go             Simulation: Bewegung, Schüsse, Kollisionen, Status
internal/game/geometry.go         Rect und AABB-Überschneidung
internal/web/server.go            Routen und Handler
internal/web/session.go           Cookie-Session, ein Spiel pro Browser
internal/web/view.go              View-Modell, Umrechnung in Prozent-Koordinaten
internal/web/templates/           index.html (Seitenrahmen), board.html (Fragment)
internal/web/static/              style.css, app.js
```

### Server-autoritativ und deterministisch

`internal/game` kennt weder HTTP noch Wanduhrzeit. Der gesamte Zustand wird über
`Step(dt)` fortgeschrieben; der Handler übergibt pro Abruf einen festen Tick von
`0.05` s. Dadurch ist die Simulation reproduzierbar (Seed + Eingaben ergeben
immer denselben Zustand) und ohne `sleep` testbar.

### HTMX-Update-Schleife

- `GET /state` schaltet das Spiel um einen Tick weiter und liefert das
  Board-Fragment zurück. Das Element `#board` fragt diesen Endpunkt per
  `hx-trigger="every 50ms"` ab und ersetzt sich selbst (`hx-swap="outerHTML"`).
- Tastendrücke werden von HTMX über `hx-trigger="keydown[…] from:body"` in
  kleine `POST /input/{action}`-Aufrufe übersetzt
  (`left-start`, `left-stop`, `right-start`, `right-stop`, `fire`, `release`).
- `POST /restart` setzt die Runde zurück.
- `app.js` verhindert nur das Scrollen des Browsers bei Spieltasten und sendet
  beim Fokusverlust ein `release`, damit keine Taste „hängen bleibt“.

Ein Spiel gehört zu einer Browser-Session (`invaders_sid`, HttpOnly-Cookie).
Der Server schützt jeden Spielzustand mit einem Mutex, da Polling und
Tastatureingaben parallel eintreffen können.

### Spielregeln

- 5 Reihen × 8 Aliens bewegen sich als Formation, prallen an den Seiten ab und
  rücken dabei eine Stufe nach unten; je weniger Aliens leben, desto schneller.
- Der Spieler hat 3 Leben und kann höchstens 2 Schüsse gleichzeitig im Flug
  haben (0,30 s Abklingzeit).
- Ein Treffer auf ein Alien gibt 10 Punkte. Ein Alien-Treffer kostet ein Leben
  und räumt die gegnerische Salve ab, damit mehrere Kugeln im selben Tick nicht
  mehrere Leben kosten.
- `Game Over` bei 0 Leben oder wenn ein Alien die Spielerlinie erreicht,
  `Gewonnen!` wenn alle Aliens zerstört sind. In beiden Fällen friert `Step`
  den Zustand ein.

## Tests

```sh
go test ./...
go test -race ./...
```

- `internal/game/game_test.go` testet die Simulation deterministisch, ohne
  echte Zeit: Bewegung und Begrenzung, Feuer-Abklingzeit, Kollisionen,
  Formationsverhalten, Leben, Niederlage/Sieg, `Reset` und Determinismus.
- `internal/web/server_test.go` testet die HTTP-Schicht als Blackbox mit
  `httptest` und echten Cookie-Jars: Seitenrahmen, Fragment, Eingaberouten,
  Session-Isolation, Neustart und statische Dateien.

## Hinweise

- HTMX wird im Seitenrahmen vom CDN geladen; die Go-Tests hängen nicht davon ab.
  Für einen Offline-Betrieb könnte `htmx.min.js` eingebettet werden.
- Die optionale WebSocket-Erweiterung wurde bewusst nicht genutzt, um ohne
  externe Go-Module auszukommen. Das 50-ms-Polling ist für ein Demo-Spiel
  ausreichend flüssig.
- Sessions liegen im Arbeitsspeicher und werden nicht abgeräumt; für einen
  dauerhaften Betrieb wäre eine TTL-/Cleanup-Strategie nötig.
