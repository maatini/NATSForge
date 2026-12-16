# Optionale Entwicklungsumgebungen für erzeugte Zielprojekte

**Status: Vorschlag, 16.12.2026 · keine Implementierungs- oder Betriebsfreigabe.**

**Ziel:** Wer unter **New project** ein Ziel erstellt, kann es anschließend auch außerhalb von NATSForge mit dokumentierter Toolchain und einem Testbefehl verwenden. Wer keine Umgebung wählt, erhält exakt das bisherige Projekt. Die Fabrik selbst bleibt bei mise.

**Empfehlung:** Ein optionales Auswahlfeld, zunächst **None** und **mise**, danach **Devbox**. Beide Anbieter liefern dieselbe Bedienidee: Werkzeuge deklarieren, lokal testen, keine automatische Installation durch die Fabrik. Nicht alle recherchierten Alternativen als Auswahl anbieten.

## 1. So soll es sich bedienen lassen

```text
New project
Project name             [inventory-api       ]
Stack                    [Go (go test)       ▾]
Development environment  [None (default)     ▾]
                         [mise — mise.toml    ]
                         [Devbox — devbox.json]
Creates setup files only. Factory runs still use the configured test contract.
                         [Create project]
```

Beispiel für **Go + mise**: Neben `go.mod`, `.gitignore` und `factory.toml` entstehen `mise.toml` und `DEVELOPMENT.md`. Die Bestätigung verweist auf diese Anleitung. Sie erklärt für ein eigenständiges Projekt: Konfiguration prüfen, gezielt vertrauen, `mise install`, `mise run test`. Für **Devbox**: Konfiguration prüfen, Devbox/Nix bereitstellen, `devbox run --pure test`. Für den verschachtelten Pfad `targets/<name>` gelten zusätzlich die Hinweise in Abschnitt 4.

Das Testkommando führt hier `go test ./...` aus. Ein leeres Gerüst muss noch keine ausführbare Anwendung oder Tests enthalten. Die Anleitung trennt **Toolchain prüfen** (z. B. `go version`) von **Tests ausführen** und nennt den erwartbaren Zustand vor dem ersten Ticket. Kein Dummy-Test für ein grünes Ergebnis.

**Grenze:** Die Auswahl gehört zum Projekt, nicht zu **New run**. Keine automatische Erkennung, keine Mehrfachauswahl, keine Änderungen an bestehenden Projekten, `mise run seed`, CLI, Worker, Gate, Docker-Image oder Modellaufrufen. Das gewählte Werkzeug muss beim Anlegen nicht installiert sein. Fehlende Werkzeuge im Fabrikprozess bleiben ein Preflight-Fehler; die Projektdatei behebt ihn nicht.

## 2. Alternativen und Auswahl

Bewertet nach Nutzen für die fünf vorhandenen Stacks, Aufwand bis zum ersten Test, zusätzlicher Infrastruktur und Wartung der Vorlagen. Dokumentenrecherche anhand der verlinkten Primärquellen, kein plattformübergreifender Praxistest.

| Werkzeug | Was es dem Projekt bringt | Empfehlung |
|---|---|---|
| [mise](https://github.com/jdx/mise/blob/main/docs/configuration.md) · [Tasks](https://github.com/jdx/mise/blob/main/docs/tasks/index.md) | Tool-Versionen und Aufgaben in `mise.toml`; bereits Voraussetzung der Fabrik. Liest auch Elternverzeichnisse. | **Zuerst**: geringer Einstieg, aber Vererbung prüfen. |
| [Devbox](https://github.com/jetify-com/devbox#readme) · [Schema](https://github.com/jetify-com/devbox/blob/main/.schema/devbox.schema.json) | Nix-Pakete und Skripte in `devbox.json`, auch für Systembibliotheken. Zusätzliche Installation, Paketauflösung und lokaler Zustand. | **Zweiter Anbieter** für Teams mit Bedarf an Systempaketen. |
| [Dev Containers](https://containers.dev/overview) | `.devcontainer/devcontainer.json` beschreibt eine containerbasierte Arbeitsumgebung für unterstützte IDEs und Tools. Containerlaufzeit, Images und deren Pflege nötig. | **Nächster Kandidat**, wenn IDE-Onboarding und gleiche Betriebssystembasis wichtiger sind als wenig Infrastruktur. |
| [devenv](https://github.com/cachix/devenv#readme) | Nix-basierte Sprachumgebungen, Dienste wie PostgreSQL, Prozesse und Tasks. Zusätzliches Nix-Wissen. | Erst bei Vorlagen mit lokalen Diensten; derzeit zu viel Überschneidung mit Devbox. |
| [Pixi](https://github.com/prefix-dev/pixi/blob/main/docs/first_workspace.md) | Plattformen, Conda-/PyPI-Abhängigkeiten, Tasks und `pixi.lock`. Paketkanäle und Plattformen müssen gepflegt werden. | Bei Python-/Data-Science-Projekten mit nativen Abhängigkeiten prüfen. |
| [asdf](https://asdf-vm.com/guide/getting-started.html) | `.tool-versions` und Plugins für mehrere Laufzeiten. Kein entsprechender Test-Task allein aus dieser Datei. | Nur bei konkretem Teamstandard; wenig Zusatznutzen neben mise. |
| [uv](https://github.com/astral-sh/uv#readme) · [direnv](https://direnv.net/) | uv verwaltet Python-Pakete und -Umgebungen; direnv lädt autorisierte Shell-Umgebungen beim Verzeichniswechsel. | uv als Python-Baustein, kein weiterer universeller Anbieter. Keine automatisch geladenen `.envrc` erzeugen. |

## 3. Gemeinsamer Vorlagenvertrag

- Eine feste interne Liste von IDs (`none`, `mise`, `devbox`) und unterstützten Stack-Kombinationen steuert Formular und serverseitige Validierung. Nur freigegebene Kombinationen anbieten. Fehlendes Feld bedeutet `none`; unbekannte oder nicht unterstützte Werte vor dem ersten Schreibzugriff ablehnen. Keine freien Shell-Befehle, Pfade, Paketquellen oder Versionsfelder aus dem Formular.
- Pro Anbieter und Stack deterministisch Dateien aus lokalen Vorlagen rendern, ohne Netzwerk, Unterprozesse oder LLM. Kein Plugin-System. Konfiguration und kurze englische `DEVELOPMENT.md` sind die Übergabe an Entwickler, kein zusätzlicher Zustand in der Fabrik. Keine absoluten Fabrikpfade.
- Das bestehende [Testvertragsmodell](../../TARGET-CONTRACT.md) liefert die Soll-Kommandos. Für Nicht-Python die Argumentliste einmal definieren und für `factory.toml` und lokalen Task verwenden. Für Python den eingebauten Standard beibehalten, **keine `factory.toml` erzeugen**. Die lokalen Tasks führen Tests aus, nicht die RED-Prüfung oder die Gate-Logik.

| Stack | Zu validierende Toolchain | Nutzlast von `test` |
|---|---|---|
| Python | Python 3.11, uv und explizit versioniertes pytest, unabhängig von der Fabrik-venv | `python -m pytest -q` |
| Go | Gepflegte Go-Version kompatibel mit `go 1.22` in `go.mod` | `go test ./...` |
| Java | JDK 17 und Maven passend zu `pom.xml` | `mvn test` |
| Node.js | Unterstützte Node-LTS-Version inklusive npm; vorhandenes Testskript prüfen | `npm test` |
| Rust | Festgelegte stabile Rust-Version inklusive Cargo; Linker auf Referenzplattform prüfen | `cargo test` |

Anbieterspezifische Paketnamen und konkrete Versionen erst nach erfolgreicher Auflösung festschreiben, kein `latest`. Für Python [uv run](https://github.com/astral-sh/uv/blob/main/docs/guides/scripts.md) mit `--no-project`, isolierter Umgebung und festem pytest-Paket als lokalen Wrapper erproben. Keine zweite Abhängigkeitsliste für die Fabrik. Beschreiben, wie spätere Projektabhängigkeiten ergänzt werden. Keine erfundenen Lockdateien: Erst der Anbieter löst sie lokal auf. Generierte Locks wie `devbox.lock` nicht als Cache behandeln; ohne aufgelöste Locks keine identischen Builds versprechen.

## 4. Zwei Voraussetzungen vor der Freigabe

1. **Fabrik und Ziel trennen.** Das [übergeordnete `mise.toml`](../../../mise.toml) lädt `.env`, aktiviert `.venv` und setzt `PYTHONPATH` und `FACTORY_ROOT`. Ein eigener `test`-Task allein trennt das nicht. Kleiner Versuch mit mise 2026.12.9 und künstlichen Variablen: [MISE_CEILING_PATHS](https://github.com/jdx/mise/blob/main/settings.toml) auf das absolute `targets/` gesetzt verhindert das Laden der Elternkonfiguration, entfernt aber keine bereits exportierten Werte. Daher den Einstieg aus einer sauberen Shell **vor dem Verzeichniswechsel** testen und dokumentieren; alternativ das Projekt außerhalb des Fabrikbaums öffnen. Mindestversion prüfen. Auch [Devbox `--pure`](https://github.com/jetify-com/devbox/blob/main/internal/boxcli/run.go) ist keine Sandbox. Keine Secrets kopieren, keine Hooks oder automatischen Vertrauensfreigaben. Änderungen aus Apply vor lokaler Ausführung erneut prüfen.
2. **Lokale Artefakte nicht in die Fabrik kopieren.** [`prepare_source_repo`](../../../orchestrator/worktree.py) kopiert Ziele ohne eigenes `.git` vor der Git-Initialisierung mit `shutil.copytree`. `.gitignore` allein verhindert das Kopieren von `.devbox/`, virtuellen Umgebungen oder das Folgen ihrer Links nicht. Pro Anbieter lokale Verzeichnisse ermitteln, externe Caches bevorzugen. Falls erforderlich, nur bestätigte, reservierte Cache-Verzeichnisse im Zielstamm **vor** dem Kopieren ausnehmen und die Auswirkungen auf bestehende Ziele prüfen. Keine pauschale Gate-Ausnahme. Konfiguration, Anleitung, Locks und Nutzdateien müssen erhalten bleiben. Ohne sicheren Folgelauf keinen Anbieter freigeben.

## 5. Umsetzungsreihenfolge

### A. Machbarkeit vor UI

- [ ] In temporären Projekten Go und Python für beide Anbieter erproben, jeweils verschachtelt und eigenständig. Test mit künstlichem Secret-Marker, fremder venv und Eltern-Task: Ziel verwendet weder Marker noch Fabrikwerkzeuge aus der Elternkonfiguration. Geänderte Dateien, Links, Paketversionen und Plattformgrenzen festhalten.
- [ ] In `tests/test_worktree.py` zuerst den Folgelauf nach lokaler Nutzung mit Cache und Link auf ein externes Testverzeichnis nachstellen. Falls nötig, Kopierregel aus Abschnitt 4 separat umsetzen. Keine unerwarteten Änderungen für `none`.

### B. Gemeinsamer Generator und mise

- [ ] Zuerst `tests/test_project_environments.py`: bisherige Dateiinhalte je Stack bei fehlender Option und `none` vergleichen, TOML parsen, Toolchain und Task gegen den **tatsächlich geladenen** Vertrag prüfen. Ungültige Kombination erzeugt keinen Ordner. Bestehende Dateien und Symlinks nie überschreiben.
- [ ] In `monitor/project_environments.py` Vorlagen und erlaubte Kombinationen bündeln. `monitor/scaffolding.py` und `RunManager.create_project` in `monitor/runs.py` um die optionale Auswahl ergänzen. Alle Dateien vor dem Schreiben validieren. Die bestehende Verweigerung vorhandener Projektordner beibehalten.
- [ ] Zuerst HTTP-Tests in `tests/test_monitor_runs.py`, dann `monitor/routes/tasks.py` und `monitor/templates/partials/new_project.html` erweitern. Altes POST ohne Feld, gültige Auswahl, manipuliertes Feld, Token-Prüfung und erhaltene Auswahl nach Namensfehler testen. Keine neue Route. Bestätigung mit Hinweis auf die Anleitung, kein automatischer Start.
- [ ] Alle fünf mise-Kombinationen mit kleinen temporären Beispieltests prüfen. Nur bestätigte Kombinationen freigeben.

### C. Devbox und Dokumentation

- [ ] JSON-Vorlagen mit `packages` und `shell.scripts.test` ergänzen. Dieselbe Testmatrix wie bei mise, zusätzlich echte Paketauflösung, `--pure`, Lockdatei, `.devbox/` und zweiter Start. Keine Nix-Installation als Voraussetzung für die Fabrik oder ihre schnelle Testsuite.
- [ ] `docs/MONITOR.md`, `docs/TARGET-CONTRACT.md` und `docs/THREAT-MODEL.md` um Auswahl, Vertrauen, lokalen Start und Unterschied zum Gate ergänzen. Linux zuerst, macOS und Windows/WSL nur nach geprüftem Nachweis ausweisen.

## 6. Abnahme und spätere Entscheidungen

- [ ] **Kompatibilität:** Alle fünf bisherigen Gerüste bleiben ohne Auswahl bytegleich. Bestehende Projekte, Seed, Testverträge und die drei Startwege bleiben unverändert. Keine neuen Rollen, Strategien, Events oder Evidence-Quellen.
- [ ] **DX:** Je angebotener Kombination gelingt aus einer frischen Kopie mit installiertem Anbieter der dokumentierte Einstieg ohne manuelle Dateiänderung. Ein grüner und ein absichtlich fehlschlagender Beispieltest liefern den richtigen Exitstatus. Keine Abhängigkeit vom Fabrikverzeichnis. Nach lokaler Nutzung gelingt der nächste Worktree-Aufbau ohne Cache-Kopie.
- [ ] **Prüfung:** `mise run lint`, `mise run typecheck`, `mise run test` ohne zusätzliche Anbieter, Netz oder NATS. Echte Toolchain-Tests separat und ausdrücklich aktiviert, mit dokumentierter Plattform und Version. Keine Host-UI oder Modellaufrufe erforderlich.

**Später separat entscheiden:** Nachrüstung bestehender Projekte mit Vorschau und Konfliktprüfung; Dev Containers bei IDE-Bedarf; Ausführung *innerhalb* der gewählten Umgebung durch die Fabrik nur mit eigenem Entwurf für Vertrauen, Preflight, RED, Gate, Docker und Resume. Keine dieser Erweiterungen ist Voraussetzung für die erste Auslieferung.
