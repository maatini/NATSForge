# Reversi

Reversi (Othello) für zwei Personen am selben Gerät.

Backend: [FastAPI](https://fastapi.tiangolo.com/). Frontend: serverseitig
gerenderte HTML-Fragmente, die [HTMX](https://htmx.org/) austauscht. Die
gesamte Spiellogik läuft in Python (`reversi/game.py`); im Browser gibt es
kein eigenes Spiel-JavaScript.

## Starten

```bash
uvicorn reversi.app:app --reload
```

Danach im Browser <http://127.0.0.1:8000> öffnen.

## Tests

```bash
python -m pytest -q
```

## Hinweise

- Spiele liegen nur im Speicher des laufenden Prozesses. Nach einem Neustart
  sind sie weg; es gibt keine Datenbank.
- Kein Login, kein Netzwerkspiel, keine KI – beide Spieler benutzen dasselbe
  Gerät.
