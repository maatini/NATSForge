# Zielprojekt und Testvertrag

[Dokumentation](README.md) · [Projekt verwenden als PDF](cheatsheet-verwendung.pdf)

## Welcher Stand wird bearbeitet?

`--repo` bezeichnet das **Ziel**, nicht den NATSForge-Quellbaum. Bei einem Git-Repo entsteht der Arbeitsbaum von `HEAD`. Nicht gespeicherte oder uncommittete Änderungen des Arbeitsverzeichnisses sind damit keine Grundlage für ein Folgeticket. Für einen Ordner ohne eigenes `.git` erstellt die Fabrik unter `_sources/<taskId>` eine interne Kopie mit Git-Basis. Das Original bekommt dadurch kein `.git`.

Ein Apply kopiert geprüfte Dateiveränderungen ohne Commit. Vor einem Folgeticket die Übernahme prüfen und bei einem Git-Ziel den gewünschten Basisstand selbst in Git festhalten. Ein neuer Lauf ist kein Anschluss an den alten Worktree.

## Ticket formulieren

Ein prüfbares Ticket nennt Ziel, bestehende Schnittstelle, Beispiele und Nicht-Ziele. Beispiel:

```text
# Leere Suchanfragen
Die vorhandene Funktion search(query) soll bei leerer Eingabe [] liefern.
Auch search("   ") liefert []. Für search("abc") bleibt die Reihenfolge gleich.
Ergänze Regressionstests. Ändere weder die HTTP-API noch das Datenmodell.
```

## `factory.toml` im Zielstamm

Ohne Datei gilt für Python der eingebaute pytest-Vertrag. Nicht-Python-Marker wie `go.mod`, `pom.xml`, `build.gradle`, `package.json` oder `Cargo.toml` erfordern normalerweise einen expliziten Vertrag. Die Abschnitte `[gate]` und `[tester]` gehören zusammen. Beispiel für ein Python-Ziel:

```toml
[gate]
command = ["python", "-m", "pytest", "-q"]
green_exit_codes = [0]

[tester]
write_roots = ["tests"]
tester_red_exit_codes = [0, 5]
```

- `command` ist eine Argumentliste, keine Shell-Zeile. Im Worktree müssen Testwerkzeug und Zielabhängigkeiten verfügbar sein. `mise run install` installiert nur die Fabrikabhängigkeiten.
- `green_exit_codes` benennt erfolgreiche Ergebnisse. Bei pytest darf Exit `5` (keine Tests) das Gate und die Refactor-Baseline nie bestehen.
- `tester_red_exit_codes` schließt diese Exitcodes vom Nachweis eines fehlgeschlagenen Tests (RED) aus. Ohne explizite Angabe im eigenen Vertrag gelten die `green_exit_codes`. Beim Python-Standard belegt Exit `1` RED. Auch Exit `2` ist zulässig, etwa wenn die Tests wegen einer noch fehlenden Implementierung nicht geladen werden können. Exit `0` und `5` sind ausgeschlossen. Für einen eigenen pytest-Vertrag daher `5` zusätzlich angeben.
- `write_roots` begrenzt die Schreiborte des Testers. Bestehende Tests sind standardmäßig eingefroren. Nur bei fachlich notwendiger Änderung einzelne vorhandene Dateien mit `mutable_existing = ["tests/test_protocol.py"]` unter `[tester]` benennen. Danach gilt der Tester-Lock für die neue Fassung. `.` ist breit und verändert die Lock-Semantik; engere Verzeichnisse bevorzugen.
- `[gate].ignored_allow` erlaubt gezielt ignorierte Build-Ausgaben wie `target/`. Es fügt sie nicht zum Changeset hinzu. Unerwartete ignorierte Dateien können einen Gate-Reject auslösen.

Bei einem ungültigen Vertrag oder einer fehlenden Gate-Binary lehnt der deterministische Preflight den Auftrag vor dem ersten Agenten ab. Die CLI meldet dann regulär Exit `1`. Die Kombination einer expliziten Output-Strategie mit `--apply` führt bereits vor dem Start zu Exit `2`. Werkzeuge im selben Umfeld prüfen, in dem UI bzw. Worker starten. Wenn der Testbefehl nach dem Tester nicht startet, ein Timeout erreicht oder durch ein Signal beendet wird, endet der Lauf mit Exit `1` und einer Diagnose. `implement` startet dann keinen Builder. `test-only` liefert erst nach bestätigtem RED die Tests und ihren Lock. Die Ausführungsdiagnose ist unabhängig vom Exitcode des Testwerkzeugs. Ein eigenes Werkzeug kann zum Beispiel die Codes `124` und `127` regulär zurückgeben.

`FACTORY_SANDBOX=docker` führt den eingefrorenen Testbefehl im konfigurierten Image aus. Das Image braucht seine eigenen Abhängigkeiten. Die Fabrik erfasst Startfehler, Timeout und Signalabbruch des Docker-Prozesses. Für reguläre Docker-Exits steht ihr nur der Exitcode des Docker-CLI zur Verfügung. Docker kann Fehler beim Start im Container über dieselben Codes melden wie ein Testwerkzeug.

## Mitgelieferte Beispiele

| Ziel | Vertrag | Besonderheit |
|---|---|---|
| [target](../examples/target) | Python-Standard | [Fake-Demo](../README.md#3-testlauf-ohne-ki) ohne Modell |
| [pomodoro](../examples/pomodoro/factory.toml) | `python3 -m pytest -q` | Tester unter `tests/` |
| [invaders-go](../examples/invaders-go/factory.toml) | `go test ./...` | Go-Toolchain erforderlich; Beispiel mit `mutable_existing` |
| [web-app](../examples/web-app/factory.toml) | `mvn test` | Maven im `PATH`; Frontend-Tests separat nach [Projektanleitung](../examples/web-app/README.md) |

**Create new target** erkennt Python, Go, Java, Node oder Rust aus dem Tickettext und ergänzt fehlende Gerüstdateien unter `examples/<name>`. Bestehende Dateien bleiben erhalten. Bei einem widersprechenden Stack-Marker wird die Anlage abgelehnt. Gerüst und Tests vor dem Einsatz auf den gewünschten Stack abstimmen.
