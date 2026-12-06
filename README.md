<p align="center">
  <img src="docs/natsforge-og.jpg" alt="NATSForge — isolated agents, evidence on JetStream" width="100%">
</p>

# NATSForge

Eine kleine Software-Fabrik. Du schreibst, was gebaut werden soll. Getrennte Agenten planen, testen, bauen, prüfen und reviewen. Am Ende gibt es ein klares Ja oder Nein.

**Die Regel:** Nur was auf [NATS JetStream](https://docs.nats.io/nats-concepts/jetstream) steht, zählt als Beweis.

<p align="center">
  <img src="docs/diagram-pipeline.svg" alt="Pipeline: Ticket, Orchestrator, Planner, Tester, Builder, Gate, Reviewer. Evidence fließt über NATS JetStream." width="100%">
</p>

## 101 — so funktioniert es

NATSForge nimmt eine Aufgabe und lässt sie automatisch bearbeiten. Die Aufgabe steht in einem **Ticket** (eine Markdown-Datei).

Fünf Programme arbeiten nacheinander, in getrennten Prozessen. Ein sechstes (Researcher) ist optional davor:

1. Der **Planner** schreibt einen Plan als Sidecar. Kein Code.
2. Der **Tester** schreibt zuerst die Tests. Nur unter den `write_roots` aus `factory.toml` (Default `tests/`).
3. Der **Builder** schreibt den Code, der die Tests grün macht.
4. Das **Gate** prüft deterministisch: den konfigurierten Testbefehl, Diff, `file.changed`.
5. Der **Reviewer** darf nur ablehnen. Schweigen gilt als Bestanden.

Sie teilen kein Gedächtnis. Gate und Reviewer bekommen das Ticket nicht. Sie dürfen den Chat der anderen Agenten nicht sehen.

Die einzige gemeinsame Quelle ist ein Nachrichten-Stream: **NATS JetStream**, Stream-Name `FACTORY`. Jeder Werkzeug-Aufruf und jede Dateiänderung landet sofort dort. Das nennen wir **Evidence** — den Beweis, dass etwas wirklich passiert ist.

Am Ende stehen **Gate** und **Review**: `passed` oder `rejected`. Ein erfolgreicher Lauf lässt die Änderungen im Worktree. Mit `--apply` kopiert der Orchestrator die geprüften Änderungen anschließend nach `--repo` (ohne Commit); ohne das Flag nennt die Ausgabe den passenden Befehl. Der Exit-Code ist `0` oder `1`.

### Die wichtigen Wörter

| Wort | Einfach gesagt |
| --- | --- |
| Ticket | Deine Aufgabe in einer Markdown-Datei. |
| Orchestrator | Das Steuerprogramm. Es startet die Stufen. |
| Worktree | Eine isolierte Kopie des Projekts. Das Original bleibt unberührt. |
| Planner | Schreibt den Plan. Kennt das Ticket. Schreibt keinen Code. |
| Tester | Schreibt zuerst die Tests. Nur unter den `write_roots` aus `factory.toml`. |
| Builder | Schreibt den Code in dieser Kopie. Kennt Ticket und Plan. |
| Gate | Deterministische Prüfung: konfigurierter Testbefehl, Diff, Events. Kennt das Ticket nicht. |
| Reviewer | Qualitätsblick. Kennt das Ticket nicht. Darf nur ablehnen. |
| Researcher | Optional. Einziger Agent mit Web. Schreibt Research als Sidecar. |
| Sidecar | Plan und Research unter `_meta/{taskId}/`. Nicht im git Diff. |
| Repair | Nach Gate-Reject nur Builder+Gate nochmal, höchstens zweimal. |
| NATS JetStream | Der Nachrichten-Speicher. Hier liegt der Beweis. |
| Merge allowed | Ob Gate und Review bestanden sind. Mit `--apply` werden die Änderungen danach nach `--repo` übernommen, ohne Commit. |

### Isolation

Planner, Tester und Builder kennen das Ticket. Gate und Reviewer nicht. Zwischen ihnen liegt nur der Stream.

<p align="center">
  <img src="docs/diagram-isolation.svg" alt="Ticket-seitig links, Gate und Reviewer rechts. Die einzige Brücke ist NATS JetStream." width="100%">
</p>

Der Builder darf nur in seinem Worktree schreiben. Bash außerhalb dieser Kopie wird verweigert. `git commit`, `git push` und `git merge` sind im Builder-Bash gesperrt. Der Tester darf nur unter den `write_roots` aus `factory.toml` schreiben (Default `tests/`). Plan und Research liegen neben dem Worktree, nicht darin.

## Dein erster Lauf

Du brauchst:

- [mise](https://mise.jdx.dev/) (legt Python 3.11 und die venv an)
- `git` (Worktrees und Diffs)
- Docker mit Compose v2 (`docker compose`; `--wait` braucht v2.17 oder neuer) **oder** `nats-server` mit JetStream

Das Projekt läuft auf Linux, macOS und Windows. Pfade, venv und Tasks kommen aus `mise.toml`; es gibt keine Homebrew- oder macOS-Pflicht.

### 1. Projekt einrichten

```bash
git clone https://github.com/maatini/NATSForge.git
cd NATSForge
mise trust
mise install
mise run install          # uv pip install -r requirements.txt
cp .env.example .env
mise run doctor           # prüft Python, git, Docker/nats-server
```

Unter Windows kopierst du stattdessen mit `copy .env.example .env` (cmd) oder `Copy-Item .env.example .env` (PowerShell).

### 2. NATS starten

NATS läuft als Docker-Container. Die Compose-Datei `compose.yaml` pinnt das Image, aktiviert JetStream und wartet auf den Healthcheck:

```bash
mise run nats          # docker compose up -d --wait
mise run nats:status   # Container und Health
mise run nats:logs     # Logs folgen
mise run nats:down     # stoppen
mise run nats:reset    # stoppen und JetStream-Volume löschen
```

Der Container bindet nur `127.0.0.1` (4222 NATS, 8222 Monitoring). Die JetStream-Daten liegen im benannten Volume `natsforge_jetstream`. Docker Desktop, Docker Engine unter Linux und WSL2 verhalten sich gleich.

Ohne Docker geht der Host-Server weiterhin:

```bash
mise run nats:native   # nats-server -js -m 8222 -sd .nats-store
```

JetStream muss an sein. Fehlt der Stream `FACTORY`, legt der Orchestrator ihn an (Limits-Retention, 7 Tage, max. 10.000 Messages, Subject `factory.>`).

### 3. Testlauf ohne KI

Das Zielprojekt ist `examples/target`. Dort fehlt `add()`. Das Sample-Ticket verlangt `add(a, b)` plus einen Test.

Wie die Fabrik ein Ziel testet, steht in `factory.toml` im Repo-Root: `[gate].command` ist eine argv-Liste (ohne Shell), `[tester].write_roots` sind die erlaubten Schreibpfade. Fehlt die Datei, gilt der Python-Default: `python -m pytest -q`, grün bei Exit `0` und `5`, Writes nur unter `tests/`. Ein zweites Zielprojekt zeigt den Go-Pfad: [examples/target-go](examples/target-go) mit [examples/sample_ticket_go.md](examples/sample_ticket_go.md). Die Fabrik-Suite selbst braucht kein Go. Der Java-Pfad liegt in [examples/target-spring](examples/target-spring) (Java 17, Maven) mit [examples/sample_ticket_spring_boot.md](examples/sample_ticket_spring_boot.md) und [examples/sample_ticket_spring_boot_diagonal_sequences.md](examples/sample_ticket_spring_boot_diagonal_sequences.md); dafür muss `mvn` im PATH liegen.

Ohne API-Key, mit den mitgelieferten Fake-Agenten (gleiche Events, gleiche Gate-Logik, kein Sprachmodell):

```bash
python -m orchestrator.main \
  --ticket examples/sample_ticket.md \
  --repo examples/target \
  --planner tests/fakes/fake_planner.py \
  --tester tests/fakes/fake_tester.py \
  --builder tests/fakes/fake_builder.py \
  --verifier tests/fakes/fake_verifier.py \
  --reviewer tests/fakes/fake_reviewer.py
```

Erwartete Ausgabe:

```text
taskId:        e54a8a5f-2f50-45d5-b9fa-49b93e7ee428
gate:          passed
review:        passed
repairs:       0
reason:        tests passed; events and diff present
worktree:      .../.factory-worktrees/e54a8a5f-2f50-45d5-b9fa-49b93e7ee428
Merge allowed: yes
```

Im Worktree liegt danach:

```python
def add(a, b):
    return a + b
```

plus `tests/test_utils.py` mit `assert add(2, 3) == 5`. Der Plan liegt daneben unter `_meta/{taskId}/plan.md`, nicht im Diff.

### 4. Lauf mit echtem Modell

Trage in `.env` einen Key ein. Default ist DeepSeek V4.1 Flash (`FACTORY_MODEL=deepseek-flash`) über die Anthropic-kompatible API. Das SDK liest den Namen `ANTHROPIC_API_KEY` auch dann, wenn der Upstream DeepSeek ist.

```bash
# .env: ANTHROPIC_API_KEY=<DeepSeek-Key von https://platform.deepseek.com>
python -m orchestrator.main --ticket examples/sample_ticket.md --repo examples/target
```

Kurzform: `mise run run`.

Das Gate braucht keinen Key. Es entscheidet nur über pytest, Diff und Events. Fehlt der Key, fällt der Reviewer auf Bestanden zurück. Planner, Tester und Builder brauchen den Key (oder die Fake-Module aus Schritt 3).

Researcher ist standardmäßig aus. Einschalten mit `--researcher` (dann `agents.researcher`) oder `--researcher pfad/zum/modul`.

### 5. Die Event-Kette anschauen

<p align="center">
  <img src="docs/diagram-events.svg" alt="Event-Kette auf Stream FACTORY von created über plan, gate und review bis completed." width="100%">
</p>

```bash
python -m monitor.cli --task-id <taskId>
python -m monitor.cli --task-id <taskId> --live     # Replay, dann Follow bis factory.task.completed
python -m monitor.cli --task-id <taskId> --json
```

Kurzform über mise: `mise run monitor -- --task-id <taskId> [--live]`.

Dieselbe Event-Kette im Browser, localhost only:

```bash
mise run ui
# http://127.0.0.1:8765/  — Task-Liste, Detail, Live-SSE
# Port: MONITOR_PORT (default 8765). Bind immer 127.0.0.1.
```

Die UI liest nur JetStream `FACTORY` (plus Ticket/Plan/Research, wenn die Dateien noch da sind). Sie startet keine Agenten und ersetzt die CLI nicht.

Die Detailseite zeigt zusätzlich eine abgeleitete Stufen-Historie statt nur einer flachen Event-Liste. Jede Stufe bekommt eine Karte mit vier Blöcken:

| Block | Zeigt |
| --- | --- |
| Order | welcher Plan, welches Ticket, welche Research-Vorlage die Stufe erhalten hat |
| Work | die Tool-Aufrufe und Dateiänderungen in Stream-Reihenfolge, als Satz gelesen |
| Artifacts | Pfad, Diff-Größe und Diff-Hash jeder Dateiänderung |
| Result | Status, Gate-/Review-Entscheidung und den vollständigen Begründungstext |

Darüber stehen Lauf-Kontext (Ticket, Repo, Worktree, Sidecar) mit Pfad-Geltungsbereich (`outside worktree`, `git worktree`, `sidecar (inside worktree)`) und eine Kopier-Schaltfläche. Während ein Task läuft, aktualisieren sich Stufenblock und Quellen (Ticket, Plan, Research) alle zwei Sekunden; nach `factory.task.completed` holt die Seite den Endstand einmalig und hört dann auf zu pollen. Die rohe Event-Tabelle bleibt darunter aufklappbar und ist weiterhin die unveränderte Grundwahrheit.

Beispiel-Replay:

```text
factory.task.created       agent=orchestrator
factory.agent.started      agent=planner
factory.plan.published     agent=planner
factory.agent.finished     agent=planner   status=ok
factory.agent.started      agent=tester
factory.file.changed       agent=tester    path=tests/test_utils.py
factory.agent.finished     agent=tester    status=ok
factory.agent.started      agent=builder
factory.tool.call          agent=builder   Write utils.py
factory.file.changed       agent=builder   path=utils.py
factory.agent.finished     agent=builder   status=ok
factory.verifier.started   agent=verifier
factory.gate.passed        agent=verifier  pytest passed; events cover the diff
factory.agent.started      agent=reviewer
factory.review.passed      agent=reviewer
factory.task.completed     agent=orchestrator
```

Jedes Event ist JSON. Das Feld `type` ist identisch mit dem NATS-Subject.

```json
{
  "taskId": "e54a8a5f-2f50-45d5-b9fa-49b93e7ee428",
  "agentId": "builder",
  "timestamp": "2026-12-05T10:33:27.729792+00:00",
  "type": "factory.agent.started",
  "payload": {}
}
```

## Flags

| Flag | Bedeutung |
| --- | --- |
| `--ticket` | Pfad zum Ticket (Markdown) |
| `--repo` | Git-Repo oder Verzeichnis, aus dem der Worktree entsteht |
| `--nats-url` | Default `nats://127.0.0.1:4222` bzw. `NATS_URL` |
| `--max-turns` | Schritt-Limit für den Agenten (SDK `max_turns`) |
| `--timeout` | Timeout **pro Stufe** in Sekunden, auch Repair-Builder |
| `--cleanup` | Worktree und `_meta/{taskId}` nach dem Lauf entfernen |
| `--apply` | Nach `gate: passed` und `review: passed` die Worktree-Änderungen nach `--repo` kopieren |
| `--planner` | Default `agents.planner` |
| `--tester` | Default `agents.tester` |
| `--builder` | Default `agents.builder` |
| `--verifier` | Default `agents.verifier` (das Gate) |
| `--reviewer` | Default `agents.reviewer` |
| `--researcher` | Optional. Ohne Wert: `agents.researcher`. Default aus. |
| `--max-repairs` | Extra Builder+Gate nach Gate-Reject. Default `2` bzw. `FACTORY_MAX_REPAIRS` |

Exit-Code `0` nur wenn das letzte Gate `passed` ist **und** `factory.review.passed` existiert. Jeder andere Fall (Reject, Timeout, Crash, grüner Tester) endet mit `1` und `Merge allowed: no`.

## Ergebnis übernehmen

Ein Lauf endet im Worktree. `--apply` kopiert die geprüften Änderungen nach `--repo`:

```bash
python -m orchestrator.main --ticket examples/sample_ticket.md --repo examples/target --apply
```

Der Apply-Schritt läuft nur nach `gate: passed` und `review: passed`; bei einem Reject bleibt das Ziel unverändert. Übernommen werden Schreibungen und Löschungen aus `git status`; ignorierte Build-Ausgaben nicht. Das Ziel bleibt uncommitted. Für einen bereits beendeten Lauf genügt:

```bash
python -m orchestrator.apply --worktree .factory-worktrees/<taskId> --repo examples/target
```

Nach dem Tester muss der Testbefehl rot sein: ein Exit-Code aus `green_exit_codes` wird abgelehnt, der Builder startet nicht. Beim Python-Default sind das `0` (grün) und `5` (keine Tests); Collection-Fehler (zum Beispiel fehlendes `add()`, Exit `2`) zählen als rot.

Repair läuft nur nach einem Gate-Reject, und nur wenn der Builder schon einmal gelaufen ist. Reviewer-Reject beendet den Lauf ohne Repair.

Planner, Tester und Builder bekommen `--ticket`. Gate und Reviewer **nicht**. Sie lesen nur Worktree-Diff und die Event-Kette aus NATS.

## Isolation im Detail

| Grenze | Umsetzung |
| --- | --- |
| Dateisystem | Builder arbeitet nur im git worktree. `Write`/`Edit` außerhalb und Bash mit cwd außerhalb werden per Hook und `can_use_tool` verweigert; `git commit`/`push`/`merge` im Builder-Bash sind gesperrt. Tester-Writes nur unter den `write_roots` aus `factory.toml` (Default `tests/`). |
| Sidecar | Plan und Research unter `{worktree_root}/_meta/{taskId}/`. Nicht im git Diff, nicht im Gate. |
| Prozesse | Orchestrator startet jede Stufe mit `subprocess`. Getrennte PIDs, getrennte Claude-Sessions (`query()` startet immer frisch). |
| Kontext | Gate und Reviewer haben kein `--ticket`, kein `--plan`, kein `--research`. Reviewer importiert weder Builder noch Tester noch Planner. |
| Evidence | Keine internen Logs als Ersatz. Jeder Tool-Call und jede Dateiänderung wird sofort nach NATS publiziert (Retry). |
| Gate | Deterministisch: konfigurierter Testbefehl grün, nicht-leerer Diff, jede Diff-Datei hat `factory.file.changed`. Kein LLM. |
| Reviewer | Darf nur rejecten. Fehlende `REVIEW:`-Zeile oder fehlender API-Key gelten als Bestanden. |
| Merge | Kein automatischer Merge. `--apply` kopiert die geprüften Worktree-Änderungen nach `--repo`; `Merge allowed` sagt, ob Gate und Review bestanden sind. |

Design: [docs/superpowers/specs/2026-12-05-multi-agent-pipeline-design.md](docs/superpowers/specs/2026-12-05-multi-agent-pipeline-design.md).

## Tests

```bash
mise run test
# python -m pytest tests/ -q
```

Die Suite startet für Integrationsfälle einen eigenen NATS auf einem freien Port. Ein laufender NATS auf 4222 ist dafür nicht nötig, und der Dev-Container aus `mise run nats` bleibt unberührt. Liegt `nats-server` im PATH, nutzt sie den Host-Prozess. Sonst startet sie `nats:2.11-alpine` in einem temporären Container — beim ersten Docker-Lauf wird das Image einmalig geladen — und leert den Stream `FACTORY` vor jedem Test.

Das Backend erzwingst du mit `NATS_TEST_BACKEND=native` oder `NATS_TEST_BACKEND=docker`; ein anderes Image setzt `NATS_TEST_IMAGE`. Unter PowerShell lautet die Zeile `$env:NATS_TEST_BACKEND="docker"; mise run test`.

## Plattformen

| Host | Empfohlen |
| --- | --- |
| Linux | Docker Engine mit Compose-Plugin (oder `nats-server`) |
| macOS | Docker Desktop, Colima oder `nats-server` |
| Windows | Docker Desktop mit WSL2-Backend, mise und git nativ; alternativ WSL2 |

`mise run doctor` prüft Python, git und das NATS-Backend und nennt den passenden Startbefehl.

## mise-Tasks

Alle Einstiegspunkte laufen über `mise run <task>` und verhalten sich auf Linux, macOS und Windows gleich.

| Task | Was er tut |
| --- | --- |
| `install` (Alias `i`) | Python-Abhängigkeiten in die venv installieren |
| `doctor` | Python, git, Docker/Compose und das NATS-Backend prüfen |
| `nats` | NATS mit JetStream als Docker-Container starten, bis der Healthcheck grün ist |
| `nats:status` | Container-Status und Health anzeigen |
| `nats:logs` | Den Container-Logs folgen |
| `nats:down` | Container stoppen, JetStream-Volume behalten |
| `nats:reset` | Container stoppen und JetStream-Volume löschen |
| `nats:native` | Host-`nats-server` als Fallback ohne Docker |
| `test` | Fabrik-Suite ausführen (`pytest tests/ -q`) |
| `run` | Sample-Ticket durch die Pipeline schicken |
| `monitor` | Event-Kette in der Konsole, z. B. `mise run monitor -- --task-id <id>` |
| `ui` | Monitor-UI auf `127.0.0.1:8765` starten |

## Projektstruktur

```text
.
├── LICENSE                   # MIT
├── docs/
│   ├── natsforge-og.jpg      # GitHub-Banner (2560×1280)
│   ├── diagram-pipeline.svg
│   ├── diagram-isolation.svg
│   ├── diagram-events.svg
│   └── superpowers/specs/    # Design-Lock
├── mise.toml                 # Python 3.11, venv, Tasks
├── compose.yaml              # NATS JetStream als Docker-Container
├── scripts/
│   └── doctor.py             # Host-Voraussetzungen prüfen
├── requirements.txt
├── .env.example
├── orchestrator/
│   ├── main.py               # CLI, Stufen, Repair, Gate-Exit
│   ├── target_contract.py    # factory.toml: Testbefehl + write_roots
│   ├── nats_client.py        # Stream, Publish-Retry, Replay
│   └── worktree.py           # isolierte git worktrees + _meta
├── agents/
│   ├── planner.py            # Plan-Sidecar, kein Code, kein Web
│   ├── tester.py             # Tests zuerst, Writes nur write_roots
│   ├── builder.py            # Code, --plan Pflicht, kein Web
│   ├── verifier.py           # Gate: Testbefehl + Diff + Events
│   ├── reviewer.py           # Qualität, darf nur rejecten
│   └── researcher.py         # optional, einziges Web
├── events/schema.py          # Event-Vertrag
├── monitor/
│   ├── cli.py                # replay + --live
│   ├── app.py                # HTMX UI (mise run ui)
│   ├── serve.py              # plattformneutraler UI-Start
│   ├── index.py              # Stream-Projektion
│   ├── status.py             # Stage/Gate/Review aus Events
│   └── sidecars.py           # Ticket/Plan/Research, sandboxed
├── tests/fakes/              # Fake-Agenten für den Demo-Lauf
└── examples/
    ├── sample_ticket.md
    ├── sample_ticket_go.md
    ├── sample_ticket_spring_boot.md
    ├── sample_ticket_spring_boot_diagonal_sequences.md
    ├── target/               # Mini-Projekt für den Demo-Lauf
    ├── target-go/            # Go-Sample mit factory.toml
    └── target-spring/        # Java-17-Sample mit factory.toml
```

## License

MIT. Siehe [LICENSE](LICENSE).
