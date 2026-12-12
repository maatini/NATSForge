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
- Trotz des Namens nennt `tester_red_exit_codes` die Codes, die **kein RED belegen** und damit den Start des Builders verhindern. Ohne explizite Angabe im eigenen Vertrag gelten die `green_exit_codes`. Für pytest `5` daher zusätzlich angeben. Ein roter Test allein bestätigt noch nicht die richtige Fehlerursache.
- `write_roots` begrenzt die Schreiborte des Testers. Bestehende Tests sind standardmäßig eingefroren. Nur bei fachlich notwendiger Änderung einzelne vorhandene Dateien mit `mutable_existing = ["tests/test_protocol.py"]` unter `[tester]` benennen. Danach gilt der Tester-Lock für die neue Fassung. `.` ist breit und verändert die Lock-Semantik; engere Verzeichnisse bevorzugen.
- `[gate].ignored_allow` erlaubt gezielt ignorierte Build-Ausgaben wie `target/`. Es fügt sie nicht zum Changeset hinzu. Unerwartete ignorierte Dateien können einen Gate-Reject auslösen.

Ein ungültiger Vertrag oder eine fehlende Gate-Binary kann den Start mit Exit `2` beenden. Werkzeuge im selben Umfeld prüfen, in dem UI bzw. Worker starten. `FACTORY_SANDBOX=docker` betrifft nur den eingefrorenen Testbefehl; das Image braucht seine eigenen Abhängigkeiten.

## Mitgelieferte Beispiele

| Ziel | Vertrag | Besonderheit |
|---|---|---|
| [target](../examples/target) | Python-Standard | [Fake-Demo](../README.md#3-testlauf-ohne-ki) ohne Modell |
| [pomodoro](../examples/pomodoro/factory.toml) | `python3 -m pytest -q` | Tester unter `tests/` |
| [invaders-go](../examples/invaders-go/factory.toml) | `go test ./...` | Go-Toolchain erforderlich; Beispiel mit `mutable_existing` |
| [web-app](../examples/web-app/factory.toml) | `mvn test` | Maven im `PATH`; Frontend-Tests separat nach [Projektanleitung](../examples/web-app/README.md) |

**Create new target** erkennt Python, Go, Java, Node oder Rust aus dem Tickettext und ergänzt fehlende Gerüstdateien unter `examples/<name>`. Bestehende Dateien bleiben erhalten. Bei einem widersprechenden Stack-Marker wird die Anlage abgelehnt. Gerüst und Tests vor dem Einsatz auf den gewünschten Stack abstimmen.
