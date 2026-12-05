<p align="center">
  <img src="docs/natsforge-og.jpg" alt="NATSForge — isolated agents, evidence on JetStream" width="100%">
</p>

# NATSForge

Eine kleine Software-Fabrik. Du schreibst, was gebaut werden soll. Zwei getrennte Agenten erledigen den Rest. Am Ende gibt es ein klares Ja oder Nein.

**Die Regel:** Nur was auf [NATS JetStream](https://docs.nats.io/nats-concepts/jetstream) steht, zählt als Beweis.

<p align="center">
  <img src="docs/diagram-pipeline.svg" alt="Pipeline: Ticket, Orchestrator, Builder, Verifier, Gate. Evidence fließt über NATS JetStream." width="100%">
</p>

## 101 — so funktioniert es

NATSForge nimmt eine Aufgabe und lässt sie automatisch bearbeiten. Die Aufgabe steht in einem **Ticket** (eine Markdown-Datei).

Zwei Programme arbeiten nacheinander, in getrennten Prozessen:

1. Der **Builder** schreibt den Code.
2. Der **Verifier** prüft den Code.

Sie teilen kein Gedächtnis. Der Verifier bekommt das Ticket nicht. Er darf den Chat des Builders nicht sehen.

Die einzige gemeinsame Quelle ist ein Nachrichten-Stream: **NATS JetStream**, Stream-Name `FACTORY`. Jeder Werkzeug-Aufruf und jede Dateiänderung landet sofort dort. Das nennen wir **Evidence** — den Beweis, dass etwas wirklich passiert ist.

Am Ende setzt der Verifier ein **Gate**: `passed` oder `rejected`. Die Fabrik führt selbst keinen Merge aus. Sie sagt nur, ob ein Merge erlaubt wäre, und beendet mit Exit-Code `0` oder `1`.

### Die wichtigen Wörter

| Wort | Einfach gesagt |
| --- | --- |
| Ticket | Deine Aufgabe in einer Markdown-Datei. |
| Orchestrator | Das Steuerprogramm. Es startet alles. |
| Worktree | Eine isolierte Kopie des Projekts. Das Original bleibt unberührt. |
| Builder | Schreibt den Code in dieser Kopie. |
| Verifier | Prüft die Änderungen. Kennt das Ticket nicht. |
| NATS JetStream | Der Nachrichten-Speicher. Hier liegt der Beweis. |
| Gate | Die Prüfung. Bestanden oder nicht. |
| Merge allowed | Die Ausgabe am Ende. Kein `git merge`. |

### Isolation

Builder und Verifier sprechen nicht miteinander. Zwischen ihnen liegt nur der Stream.

<p align="center">
  <img src="docs/diagram-isolation.svg" alt="Builder und Verifier in getrennten Prozessen. Die einzige Brücke ist NATS JetStream." width="100%">
</p>

Der Builder darf nur in seinem Worktree schreiben. Bash außerhalb dieser Kopie wird verweigert. `git commit`, `git push` und `git merge` sind im Builder gesperrt.

## Dein erster Lauf

Du brauchst:

- [mise](https://mise.jdx.dev/) (legt Python 3.11 und die venv an)
- `nats-server` mit JetStream (`brew install nats-server`)

### 1. Projekt einrichten

```bash
git clone https://github.com/maatini/NATSForge.git
cd NATSForge
mise trust
mise install
mise run install          # uv pip install -r requirements.txt
cp .env.example .env
```

### 2. NATS starten

In einem eigenen Terminal:

```bash
mise run nats
# entspricht: nats-server -js -m 8222
```

JetStream muss an sein. Fehlt der Stream `FACTORY`, legt der Orchestrator ihn an (Limits-Retention, 7 Tage, max. 10.000 Messages, Subject `factory.>`).

### 3. Testlauf ohne KI

Das Zielprojekt ist `examples/target`. Dort fehlt `add()`. Das Sample-Ticket verlangt `add(a, b)` plus einen Test.

Ohne API-Key, mit den mitgelieferten Fake-Agenten (gleiche Events, gleiche Gate-Logik, kein Sprachmodell):

```bash
python -m orchestrator.main \
  --ticket examples/sample_ticket.md \
  --repo examples/target \
  --builder tests/fakes/fake_builder.py \
  --verifier tests/fakes/fake_verifier.py
```

Erwartete Ausgabe:

```text
taskId:        e54a8a5f-2f50-45d5-b9fa-49b93e7ee428
gate:          passed
reason:        pytest passed; events and diff present
worktree:      .../.factory-worktrees/e54a8a5f-2f50-45d5-b9fa-49b93e7ee428
Merge allowed: yes
```

Im Worktree liegt danach:

```python
def add(a, b):
    return a + b
```

plus `tests/test_utils.py` mit `assert add(2, 3) == 5`.

### 4. Lauf mit echtem Modell

Trage in `.env` einen Key ein. Default ist DeepSeek V4.1 Flash (`FACTORY_MODEL=deepseek-flash`) über die Anthropic-kompatible API. Das SDK liest den Namen `ANTHROPIC_API_KEY` auch dann, wenn der Upstream DeepSeek ist.

```bash
# .env: ANTHROPIC_API_KEY=<DeepSeek-Key von https://platform.deepseek.com>
python -m orchestrator.main --ticket examples/sample_ticket.md --repo examples/target
```

Kurzform: `mise run run`.

Fehlt der Key, fällt der echte Verifier auf pytest zurück. Der echte Builder braucht den Key (oder `--builder tests/fakes/fake_builder.py`).

### 5. Die Event-Kette anschauen

<p align="center">
  <img src="docs/diagram-events.svg" alt="Event-Kette auf Stream FACTORY von created bis completed." width="100%">
</p>

```bash
python -m monitor.cli --task-id <taskId>
python -m monitor.cli --task-id <taskId> --live     # Replay, dann Follow bis factory.task.completed
python -m monitor.cli --task-id <taskId> --json
```

Beispiel-Replay:

```text
factory.task.created       agent=orchestrator
factory.agent.started      agent=builder
factory.tool.call          agent=builder   Write utils.py
factory.file.changed       agent=builder   path=utils.py
factory.agent.finished     agent=builder   status=ok
factory.verifier.started   agent=verifier
factory.gate.passed        agent=verifier  pytest passed; events and diff present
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
| `--timeout` | Timeout **pro Agent** in Sekunden |
| `--cleanup` | Worktree nach dem Lauf entfernen |
| `--builder` / `--verifier` | Modul (`agents.builder`) oder `.py`-Skript |

Exit-Code `0` nur bei `factory.gate.passed`. Jeder andere Fall (Reject, Timeout, Crash) endet mit `1` und `Merge allowed: no`.

Der Builder bekommt `--ticket`. Der Verifier **nicht**. Er liest nur Worktree-Diff und die Event-Kette aus NATS.

## Isolation im Detail

| Grenze | Umsetzung |
| --- | --- |
| Dateisystem | Builder arbeitet nur im git worktree. `Write`/`Edit` außerhalb und Bash mit cwd außerhalb werden per Hook und `can_use_tool` verweigert; `git commit`/`push`/`merge` im Builder-Bash sind gesperrt. |
| Prozesse | Orchestrator startet Builder und Verifier mit `subprocess`. Getrennte PIDs, getrennte Claude-Sessions (`query()` startet immer frisch). |
| Kontext | Verifier hat kein `--ticket`, importiert `agents.builder` nicht, liest Evidence nur aus JetStream + `git diff`. |
| Evidence | Keine internen Logs als Ersatz. Jeder Tool-Call und jede Dateiänderung wird sofort nach NATS publiziert (Retry). |
| Gate | Orchestrator mergt nicht. Er gibt nur aus, ob das Gate-Event `passed` war, und setzt den Exit-Code. |

## Tests

```bash
mise run test
# python -m pytest tests/ -q
```

Die Suite startet für Integrationsfälle einen eigenen `nats-server -js` auf einem freien Port. Ein laufender NATS auf 4222 ist dafür nicht nötig.

## Projektstruktur

```text
.
├── LICENSE                   # MIT
├── docs/
│   ├── natsforge-og.jpg      # GitHub-Banner (2560×1280)
│   ├── diagram-pipeline.svg
│   ├── diagram-isolation.svg
│   └── diagram-events.svg
├── mise.toml                 # Python 3.11, venv, Tasks
├── requirements.txt
├── .env.example
├── orchestrator/
│   ├── main.py               # CLI, Prozess-Orchestrierung, Gate-Exit
│   ├── nats_client.py        # Stream, Publish-Retry, Replay
│   └── worktree.py           # isolierte git worktrees
├── agents/
│   ├── builder.py            # Claude Agent SDK, Events, Worktree-Guard
│   └── verifier.py           # frischer Kontext, Gate-Event
├── events/schema.py          # Event-Vertrag
├── monitor/cli.py            # replay + --live
└── examples/
    ├── sample_ticket.md
    └── target/               # Mini-Projekt für den Demo-Lauf
```

## License

MIT. Siehe [LICENSE](LICENSE).
