<p align="center">
  <img src="docs/natsforge-og.jpg" alt="NATSForge — isolated agents, evidence on JetStream" width="100%">
</p>

# Software-Factory Pipeline MVP

Minimales, kontrolliertes System, das ein einzelnes Software-Feature durch eine kurze Agenten-Pipeline schleust.

**Kernprinzip:** NATS JetStream ist die einzige, unabhängige Evidence-Quelle. Der Verifier startet in einem eigenen Prozess mit frischem Kontext und darf den Builder-Kontext nicht sehen. Ein Merge ist nur erlaubt, wenn `factory.gate.passed` auf dem Stream `FACTORY` liegt.

```text
Mensch --ticket--> Orchestrator --> git worktree
                       |                |
                       |                v
                       |           Builder-Prozess (Claude Agent SDK)
                       |                |  events: started, tool.call, file.changed, finished
                       |                v
                       |           Verifier-Prozess (frischer Kontext, nur Diff + NATS)
                       |                |  events: verifier.started, gate.passed|rejected
                       v                v
                    NATS JetStream Stream FACTORY  <--- Monitor (replay / --live)
```

## Voraussetzungen

- [mise](https://mise.jdx.dev/) (legt Python 3.11 und die venv an)
- `nats-server` mit JetStream (`brew install nats-server`)
- Optional für den echten LLM-Lauf: Key in `.env` als `ANTHROPIC_API_KEY` (auch bei DeepSeek)

## Setup

```bash
cd software-factory
mise trust
mise install
mise run install          # uv pip install -r requirements.txt
cp .env.example .env      # ANTHROPIC_API_KEY eintragen (DeepSeek- oder Anthropic-Key)
```

NATS lokal starten (eigenes Terminal):

```bash
mise run nats
# entspricht: nats-server -js -m 8222
```

JetStream muss aktiv sein. Der Orchestrator legt den Stream `FACTORY` automatisch an, falls er fehlt (Limits-Retention, 7 Tage, max. 10.000 Messages, Subject `factory.>`).

## Einen Durchlauf starten

Zielprojekt ist `examples/target` (eine `utils.py` ohne `add()`). Das Beispiel-Ticket verlangt `add(a, b)` plus Test.

Ohne Anthropic-Key, mit den mitgelieferten Fake-Agenten (gleiche Events, gleiche Gate-Logik, kein LLM):

```bash
python -m orchestrator.main \
  --ticket examples/sample_ticket.md \
  --repo examples/target \
  --builder tests/fakes/fake_builder.py \
  --verifier tests/fakes/fake_verifier.py
```

Echter Lauf mit Claude Agent SDK (Builder schreibt im Worktree, Verifier bewertet Diff + Events + Tests). Default in `.env.example` ist DeepSeek V4.1 Flash (`FACTORY_MODEL=deepseek-flash`) über die Anthropic-kompatible API:

```bash
# .env: ANTHROPIC_API_KEY=<DeepSeek-Key von https://platform.deepseek.com>
python -m orchestrator.main --ticket examples/sample_ticket.md --repo examples/target
```

Wichtige Flags:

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

Der Builder bekommt `--ticket`. Der Verifier **nicht** — er liest nur Worktree-Diff und die Event-Kette aus NATS.

## Event-Kette anschauen

```bash
python -m monitor.cli --task-id <taskId>
python -m monitor.cli --task-id <taskId> --live     # Replay, dann Follow bis factory.task.completed
python -m monitor.cli --task-id <taskId> --json
```

Subjects auf `FACTORY`:

`factory.task.created` · `factory.agent.started` · `factory.tool.call` · `factory.file.changed` · `factory.agent.finished` · `factory.verifier.started` · `factory.gate.passed` · `factory.gate.rejected` · `factory.task.completed`

Jedes Event ist JSON:

```json
{
  "taskId": "e54a8a5f-2f50-45d5-b9fa-49b93e7ee428",
  "agentId": "builder",
  "timestamp": "2026-12-05T10:33:27.729792+00:00",
  "type": "factory.agent.started",
  "payload": {}
}
```

`type` ist identisch mit dem NATS-Subject.

## Beispiel-Output

Orchestrator (Fake-Agenten, Sample-Ticket):

```text
taskId:        e54a8a5f-2f50-45d5-b9fa-49b93e7ee428
gate:          passed
reason:        pytest passed; events and diff present
worktree:      .../.factory-worktrees/e54a8a5f-2f50-45d5-b9fa-49b93e7ee428
Merge allowed: yes
```

Monitor-Replay derselben Task:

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

Im Worktree liegt danach:

```python
def add(a, b):
    return a + b
```

plus `tests/test_utils.py` mit `assert add(2, 3) == 5`.

## Isolation

| Grenze | Umsetzung |
| --- | --- |
| Dateisystem | Builder arbeitet nur im git worktree. `Write`/`Edit` außerhalb und Bash mit cwd außerhalb werden per Hook und `can_use_tool` verweigert; `git commit`/`push`/`merge` im Builder-Bash sind gesperrt. |
| Prozesse | Orchestrator startet Builder und Verifier mit `subprocess`. Getrennte PIDs, getrennte Claude-Sessions (`query()` startet immer frisch). |
| Kontext | Verifier hat kein `--ticket`, importiert `agents.builder` nicht, liest Evidence nur aus JetStream + `git diff`. |
| Evidence | Keine internen Logs als Ersatz. Jeder Tool-Call und jede Dateiänderung wird sofort nach NATS publiziert (Retry). |
| Gate | Orchestrator mergt nicht. Er gibt nur aus, ob das Gate-Event `passed` war, und setzt den Exit-Code. |

Wenn `ANTHROPIC_API_KEY` in `.env` fehlt, fällt der echte Verifier auf einen deterministischen Pfad zurück: pytest entscheidet das Gate. Der Builder braucht den Key (oder `--builder tests/fakes/fake_builder.py`). Das SDK liest den Namen `ANTHROPIC_API_KEY` auch dann, wenn der Upstream DeepSeek ist.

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
├── docs/natsforge-og.jpg     # GitHub-Banner (2560×1280)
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
