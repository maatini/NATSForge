# Space Invaders (Go + HTMX)

Ein klassisches Space-Invaders-Spiel für den Browser. Die komplette
Spiellogik läuft serverseitig in Go; der Browser rendert nur den Zustand und
schickt Tastatureingaben zurück. HTMX übernimmt das Polling des Boards und die
Aktualisierungen.

## Starten

```sh
go run .
```

Öffne <http://localhost:8080>. Der Port lässt sich über `PORT` überschreiben:

```sh
PORT=3000 go run .
```

## Steuerung

| Taste              | Aktion                  |
| ------------------ | ----------------------- |
| `←` / `A`          | Raumschiff nach links   |
| `→` / `D`          | Raumschiff nach rechts  |
| `Leertaste`        | Schießen                |
| Restart-Button     | Neues Spiel             |

## Spielregeln

- 55 Aliens in 5 Reihen bewegen sich als Formation. An den Seitenrändern
  steigt die Formation herab und kehrt die Richtung um.
- Aliens feuern reihum aus den Spalten (Round-Robin); getroffen wird immer vom
  untersten lebenden Alien einer Spalte.
- Treffer auf Aliens: 30 Punkte (oberste Reihe), 20 (zweite), 10 (restliche).
- Drei Leben. Ein Alien-Treffer kostet ein Leben, leert alle Alien-Geschosse
  und setzt das Raumschiff in die Mitte zurück.
- Spielende bei 0 Leben oder wenn die Formation die Spielerlinie erreicht.
  Alle Aliens zerstört → Sieg. Beide Enden zeigen ein Overlay mit Restart.

## Tests

```sh
go test ./...
go vet ./...
go test ./...   # Gate aus factory.toml
```

Die Tests sind deterministisch: keine Zufallszahlen, kein `time.Now()`, keine
`sleep`-Aufrufe. Die Engine wird über feste Ticks gesteuert.

## Struktur

```
main.go                          Einstiegspunkt, liest PORT
internal/game/game.go            deterministische Engine
internal/game/game_test.go       Engine-Tests (zuerst geschrieben)
internal/server/server.go        HTTP-Routen, Sessions, Rendering
internal/server/embed.go         //go:embed für Templates + Assets
internal/server/templates/       index.html, board.html
internal/server/static/          htmx Runtime, game.js, style.css
```

Die Templates und Assets liegen bewusst neben dem Server-Paket: `//go:embed`
kann keine Verzeichnisse oberhalb der Paketdatei einbinden. Ausgeliefert werden
sie weiterhin unter `/static/`.

## Architektur

- **Engine getrennt von HTTP.** `internal/game` kennt kein `net/http` und keine
  Templates. Der Vertrag ist `New`, `SetDirection`, `Shoot`, `Tick`,
  `Snapshot`.
- **Deterministische Simulation.** Ein Tick entspricht 100 ms. Reihenfolge:
  Spielerbewegung → Geschosse → Formationsschritt (alle 8 Ticks) →
  Alien-Schuss (alle 20 Ticks) → Kollisionen.
- **Sessions.** Pro Browser-Cookie (`si_session`, HttpOnly, SameSite=Lax)
  existiert ein `game.Game` hinter einem eigenen Mutex. Die Map der Sessions
  hat einen separaten Mutex; HTTP-Antworten werden erst nach dem Rendern in
  einen Buffer geschrieben, nie unter gehaltenem Lock.
- **Rendering.** `game.Snapshot()` kopiert den Zustand tief, damit Templates nie
  lebende Engine-Daten sehen. Der Board-Root trägt stabile `data-*`-Attribute
  (`data-status`, `data-score`, `data-lives`, `data-player-x`).
- **Polling.** Solange das Spiel läuft, trägt `#board`
  `hx-post="/game/tick" hx-trigger="every 100ms" hx-swap="outerHTML"`. Im
  Game-Over-/Win-Zustand fehlt der Trigger, dadurch stoppt das Polling von
  selbst; der Restart-Button ersetzt das Board wieder durch eines mit Trigger.

## HTMX-Asset

`internal/server/static/htmx.min.js` ist eine kleine, offline eingebettete
HTMX-kompatible Runtime. Sie implementiert genau den hier genutzten Teil des
Attribut-Protokolls (`hx-post`/`hx-get`, `hx-trigger="every …ms"`,
`hx-swap`, `hx-target`, `htmx.ajax`) und vermeidet eine CDN-Abhängigkeit.
Die Datei kann jederzeit durch den offiziellen htmx-2.x-Build ersetzt werden,
ohne dass sich am übrigen Code etwas ändert.

## Mögliche Erweiterungen

- **WebSocket-Extension:** Statt alle 100 ms zu pollen, könnte der Server
  Ticks über `ws` pushen. Die Engine ist dafür bereits vorbereitet, da sie
  zustandslos pro Tick arbeitet.
- Level/Waves, Sound, Highscores, Touch-Steuerung.
