# Zielprojekt und Testvertrag

[Dokumentation](README.md) · [Projekt verwenden](cheatsheet-verwendung.html)

## Welcher Stand wird bearbeitet?

`--repo` bezeichnet das **Ziel**, nicht den NATSForge-Quellbaum. Bei einem Git-Repo entsteht der Arbeitsbaum von `HEAD`. Nicht gespeicherte oder uncommittete Änderungen des Arbeitsverzeichnisses sind damit keine Grundlage für ein Folgeticket. Für einen Ordner ohne eigenes `.git` erstellt die Fabrik unter `_sources/<taskId>` eine interne Kopie mit Git-Basis. Das Original bekommt dadurch kein `.git`.

Ein Apply kopiert geprüfte Dateiveränderungen ohne Commit. Vor einem Folgeticket die Übernahme prüfen und bei einem Git-Ziel den gewünschten Basisstand selbst in Git festhalten. Ein neuer Lauf ist kein Anschluss an den alten Worktree.

## Lokale Entwicklung mit mise

**New project → Development environment → mise** erstellt zusätzlich `mise.toml` mit festen Werkzeugversionen und einem `test`-Task sowie `DEVELOPMENT.md` mit den Schritten für den gewählten Stack. **None** ist der bisherige Standard. Bestehende Ziele und `mise run seed` werden nicht nachgerüstet. Die Erstellung braucht weder einen Download noch eine lokale Installation der gewählten Toolchain.

**Im Fabrikbaum:** mise kann die `.env`, `.venv` und Tasks der Fabrik erben. Eine saubere Shell ohne Fabrikvariablen oder aktive venv **außerhalb** des Checkouts öffnen und vor dem Verzeichniswechsel die Suchgrenze setzen (POSIX, Pfad anpassen):

```sh
export MISE_CEILING_PATHS=/absoluter/Pfad/zu/NATSForge/targets
cd "$MISE_CEILING_PATHS/mein-projekt"
```

**Eigenständige Kopie:** Direkt im Projektstamm beginnen. In beiden Fällen mise ab 2026.12.9 verwenden, Projektcode und `mise.toml` vor dem Start und nach Apply prüfen. `mise config ls` darf nicht die Fabrikkonfiguration anzeigen. Die Suchgrenze entfernt keine bereits exportierten Variablen.

```sh
mise trust mise.toml
mise install
mise run test
```

Beim ersten Start können Downloads anfallen. Ein leeres Gerüst enthält noch keine Testfälle:

| Stack | Lokale Voraussetzungen und Testaufruf |
|---|---|
| Python | uv stellt pytest isoliert bereit, ohne Fabrik-venv; `python -m pytest -q`. Weitere Testabhängigkeiten im Task mit `--with` ergänzen. |
| Go | Paket und `_test.go` anlegen; `go test ./...`. |
| Java | Testframework in `pom.xml` ergänzen; `mvn test` kann auch ohne Tests erfolgreich sein. |
| Node.js | `npm test` mit Node 24; die mise-Vorlage verwendet ein Dateimuster für `.js`, `.cjs` und `.mjs` unter `tests/` statt eines Verzeichnisarguments. |
| Rust | System-Linker und ein Cargo-Ziel wie `src/lib.rs` erforderlich; `cargo test`. |

Der Task ist **kein Fabriklauf**. Preflight, RED, Gate und Docker verwenden weiter ihren eigenen Testvertrag und benötigen die Werkzeuge in ihrer Ausführungsumgebung. Bei Zielen ohne eigenes Git mit `mise.toml` überspringt die Quellkopie ausdrücklich ignorierte Cache-Ordner im Projektstamm (`.venv`, `.pytest_cache`, `__pycache__`, `node_modules`, `target`) bei einfachen Gerüstregeln ohne Ausnahmen. Individuelle Ignore-Regeln nicht als Schutz vor dem Kopieren vertraulicher Daten verwenden.

## Ticket formulieren

Für `implement`, `docs` und `refactor` gilt im [Vertragsentwurf v1](superpowers/specs/2026-12-13-acceptance-v1.md) **jede nicht leere Freitextzeile als Pflichtkriterium**. Das betrifft auch Überschriften und Zeilen mit „Optional:“. Mehrere Anforderungen in einer Zeile erhalten gemeinsam nur einen Review-Status. Deshalb pro Zeile eine prüfbare Aussage formulieren und vor dem Start den Wortlaut prüfen. Keine vertraulichen Daten aufnehmen: Der Reviewer erhält die Kriterien im Wortlaut. `research-only` und `test-only` folgen ihren eigenen Lieferregeln.

```text
Die vorhandene Funktion search(query) liefert für eine leere Eingabe [].
Auch search("   ") liefert [].
Für search("abc") bleibt die Reihenfolge gleich.
Ergänze Regressionstests für beide leeren Eingaben.
Ändere die HTTP-API nicht.
Ändere das Datenmodell nicht.
```

Für stabile IDs oder optionale Wünsche am Ticketende genau einen `acceptance-v1`-Block ergänzen. Der Block **ergänzt** die Freitextkriterien. Ein optionaler Wunsch darf daher nicht zusätzlich als Freitext stehen. Vollständiges Beispiel:

````markdown
Die vorhandene Funktion search(query) liefert für eine leere Eingabe [].
```acceptance-v1
{"criteria":[{"id":"empty-test","statement":"Ein Regressionstest prüft die leere Eingabe.","required":true,"proof":"review"},{"id":"example","statement":"Die README zeigt einen Beispielaufruf.","required":false,"proof":"review"}]}
```
````

`proof: "review"` verlangt eine fachliche Bewertung. `proof: "contains"` verlangt zusätzlich ein `literal` in der geänderten Datei unter `path`. Ein Texttreffer allein belegt kein korrektes Verhalten. [Auswertung im Monitor](MONITOR.md#review-mit-abnahmevertrag).

## `factory.toml` im Zielstamm

Ohne Datei gilt für Python der eingebaute pytest-Vertrag. Nicht-Python-Marker wie `go.mod`, `pom.xml`, `build.gradle`, `package.json` oder `Cargo.toml` erfordern normalerweise einen expliziten Vertrag.

### Eingebauter Python-Vertrag

Neue Python-Ziele aus dem Monitor verwenden denselben Standard wie die CLI.
Das Gerüst erstellt `pytest.ini`, `.gitignore` und `tests/__init__.py`, **keine**
`factory.toml`. Vorhandene Verträge werden nie überschrieben. Andere Stacks
behalten ihre expliziten Vorlagen.

**Bestehende Python-Ziele:** Die frühere Monitorvorlage mit `python3 -m pytest -q`,
`green_exit_codes = [0]`, `write_roots = ["tests"]` und `tester_red_exit_codes = [0, 5]`
kann Konfigurationsfehler als RED zählen. Für reine Python-Projekte vor dem nächsten
neuen Auftrag die Datei prüfen, außerhalb des Repositories sichern und nur die
unveränderte Vorlage entfernen. Eigene Regeln und gemischte Projekte gesondert
prüfen. Nicht während eines offenen Auftrags wechseln: Resume prüft den gebundenen
Vertrag. Eine längere Ausschlussliste aktiviert den Hook nicht.

Nach dem Tester prüft die Fabrik mit pytest und einem Hook, ob ein neuer Test unter `tests/` das fehlende Verhalten belegt (RED). Jeder Aufruf schreibt seinen eigenen Bericht außerhalb des Worktrees. Die Fabrik gleicht Aufrufkennung, Exitcode und gemeldete Testdateien ab. Fehlende Berichte, frühere Befunde und Textausgaben reichen für RED nicht aus.

| pytest-Exit | Entscheidung nach dem Tester |
|---|---|
| `0` | Tests grün, kein RED |
| `1` | RED bei nachgewiesenem Fehler im Aufruf eines neuen Tests. Fehler in Setup, Teardown oder Sammlung sperren die Lieferung. |
| `2` | RED nur bei der unten beschriebenen Ausnahme für fehlende Implementierungen |
| `3`, `4` | Interner Fehler oder fehlerhafter Aufruf, etwa `addopts = --unknown-project-setting` in `pytest.ini` |
| `5` oder unbekannter Code | Keine Tests oder unklarer Befund, kein RED |

Die Ausnahme für Exit `2` greift in zwei Fällen:

1. **Fehlendes Symbol in einem vorhandenen lokalen Modul:** Beispielsweise existiert `utils.py` bereits, aber `add` fehlt. Eine neue Datei `tests/test_utils.py` kann diesen Fall belegen.

```python
from utils import add

def test_add():
    assert add(2, 3) == 5
```

2. **Geplantes neues lokales Modul:** Beispielsweise importiert eine neue Testdatei `pomodoro.timer`, und der gebundene Plan nennt die geplante Quelldatei als repo-relativen Pfad in Backticks oder in einem Codeblock (`pomodoro/timer.py`). Der Plan liefert nur eine Allowlist für fehlende Module; er ersetzt weder Testlauf noch Gate. Pfade unter den Tester-Write-Roots und bereits vorhandene Dateien werden nicht aufgenommen. Ohne passenden Planpfad bleibt der Fehler abgelehnt.

```python
from pomodoro.timer import PomodoroTimer

def test_initial_state():
    assert PomodoroTimer().phase == "focus"
```

Jeder Sammelfehler muss auf einen direkten Import eines verwendeten Namens in einer neuen Testdatei zurückgehen. Alle Sammelfehler müssen vollständig durch die beiden Ausnahmen gedeckt sein. Fehlende Third-Party-Abhängigkeiten, indirekte Abhängigkeiten, Syntaxfehler, unbenutzte Importe, gemischte Sammelfehler und manuelle Abbrüche stoppen den Lauf. Für Gate und Refactor-Baseline gilt weiterhin ausschließlich Exit `0`.

### Eigene Kommandos

Die Abschnitte `[gate]` und `[tester]` gehören zusammen. Ein expliziter Vertrag verwendet die eigenen Exitcode-Regeln auch dann, wenn er pytest aufruft. Das folgende Beispiel schließt die bekannten pytest-Codes außer `1` aus. Die Prüfung per Hook entfällt.

```toml
[gate]
command = ["python", "-m", "pytest", "-q"]
green_exit_codes = [0]

[tester]
write_roots = ["tests"]
tester_red_exit_codes = [0, 2, 3, 4, 5]
```

- `command` ist eine Argumentliste, keine Shell-Zeile. Im Worktree müssen Testwerkzeug und Zielabhängigkeiten verfügbar sein. `mise run install` installiert nur die Fabrikabhängigkeiten.
- `green_exit_codes` benennt erfolgreiche Ergebnisse. Bei pytest darf Exit `5` (keine Tests) das Gate und die Refactor-Baseline nie bestehen.
- `tester_red_exit_codes` schließt diese Exitcodes vom RED-Nachweis aus. Ohne explizite Angabe gelten die `green_exit_codes`. Jeder regulär zurückgegebene Code außerhalb der Ausschlussliste zählt als RED, auch ein unbekannter Code.
- `write_roots` begrenzt die Schreiborte des Testers. Bestehende Tests sind standardmäßig eingefroren. Nur bei fachlich notwendiger Änderung einzelne vorhandene Dateien mit `mutable_existing = ["tests/test_protocol.py"]` unter `[tester]` benennen. Danach gilt der Tester-Lock für die neue Fassung. `.` ist breit und verändert die Lock-Semantik; engere Verzeichnisse bevorzugen.
- `[gate].ignored_allow` erlaubt gezielt ignorierte Build-Ausgaben wie `target/`. Es fügt sie nicht zum Changeset hinzu. Unerwartete ignorierte Dateien können einen Gate-Reject auslösen.

Bei einem ungültigen Vertrag oder einer fehlenden Gate-Binary lehnt der deterministische Preflight den Auftrag vor dem ersten Agenten ab. Die CLI meldet dann regulär Exit `1`. Die Kombination einer expliziten Output-Strategie mit `--apply` führt bereits vor dem Start zu Exit `2`. Werkzeuge im selben Umfeld prüfen, in dem UI bzw. Worker starten. Wenn der Testbefehl nach dem Tester nicht startet, ein Timeout erreicht oder durch ein Signal beendet wird, endet der Lauf mit Exit `1` und einer Diagnose. `implement` startet dann keinen Builder. `test-only` liefert erst nach bestätigtem RED die Tests und ihren Lock. Die Ausführungsdiagnose ist unabhängig vom Exitcode des Testwerkzeugs. Ein eigenes Werkzeug kann zum Beispiel die Codes `124` und `127` regulär zurückgeben.

`FACTORY_SANDBOX=docker` führt den eingefrorenen Testbefehl im konfigurierten Image aus. Das Image braucht seine eigenen Abhängigkeiten. Beim eingebauten Python-Vertrag bindet die Fabrik für den RED-Nachweis zusätzlich eine temporäre Berichtsdatei schreibbar ein. Die Fabrik erfasst Startfehler, Timeout und Signalabbruch des Docker-Prozesses. Für eigene Kommandos steht ihr bei regulären Docker-Exits nur der Exitcode der Docker-CLI zur Verfügung. Docker kann Fehler beim Start im Container über dieselben Codes melden wie ein Testwerkzeug.

## Erzeugte Ziele statt versionierter Beispielbäume

Zielbäume sind lokale Arbeitskopien unter `targets/` (gitignored; siehe [targets/README.md](../targets/README.md)). Unter `examples/` liegen nur die Tickets. Die früher mitgelieferten Apps `invaders-go`, `pomodoro`, `target` und `web-app` sind entfernt; `git archive HEAD:examples/pomodoro` ist damit obsolet.

| Ziel | Erzeugung | Vertrag |
|---|---|---|
| `targets/target` | `mise run seed` oder **New project** (Python) | Python-Standard; [Fake-Demo](../README.md#3-testlauf-ohne-ki) ohne Modell |
| `targets/target-pomodoro` | **New project** (Python) + [Ticket](../examples/pomodoro-timer.md) | Python-Standard; die ältere Beispielkonfiguration mit Exit 4 als RED ist historisch ([Analyse](ANALYSE.md#drei-reproduzierte-befunde)) |
| `targets/invaders-go` | **New project** (Go) + [Tickets](../examples/go-invaders.md) | Go-Toolchain erforderlich; Vorlage schreibt `factory.toml` |
| `targets/web-app` | **New project** (Java) + [Ticket](../examples/web-app.md) | Maven im `PATH`; Vorlage schreibt `factory.toml`, Frontend-Tests separat |

**New project** legt im Monitor ein neues Ziel unter `targets/<name>` an. Der gewählte Stack (Python, Go, Java, Node oder Rust) bestimmt Marker-Datei und Gerüst: Python nutzt den eingebauten pytest-Vertrag, die anderen Stacks erhalten eine `factory.toml`. Ein vorhandener Ordner wird abgelehnt und nie überschrieben. Gerüst und Tests vor dem Einsatz auf den gewünschten Stack abstimmen.

**New run** startet nur in vorhandenen Projekten (`targets/` und `FACTORY_UI_REPOS`); der Stack wird dort nicht mehr aus dem Tickettext erraten. Ein fehlendes Standardziel (`targets/target`) erzeugt die CLI nicht selbst, sondern beendet sich mit Exit `2` und dem Hinweis auf **New project** oder `mise run seed`. Stoppt die Triage wegen eines Stack-Hinweises (`stack_mismatch_hint`), den Testbefehl prüfen: Für eine Implementierung mit dem eingebauten pytest-Vertrag `implement` auswählen, für andere Testbefehle `factory.toml` anlegen. Danach mit einer neuen Task-ID starten.
