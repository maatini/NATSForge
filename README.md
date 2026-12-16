<p align="center">
  <img src="docs/natsforge-og.jpg" alt="NATSForge — prozessgetrennte Agenten, Evidence auf JetStream" width="100%">
</p>

# NATSForge

Eine kleine Software-Fabrik. Du schreibst, was gebaut werden soll. Getrennte Agenten planen, testen, bauen, prüfen und reviewen. Je nach Strategie entsteht ein geprüftes Änderungspaket, ein Plan oder ein Testsatz. Offene Entscheidungen zeigt der Monitor an.

**Die Software-Fabrik kennenlernen** · [Video (3:31 Min., MP4)](docs/video/NATSForge-Softwarefabrik.mp4) · [Präsentation (12 Folien, PDF)](docs/video/NATSForge-Softwarefabrik.pdf) · [Kapitel und Sprechertext](docs/video/README.md)

**Die Regel:** Nur was auf [NATS JetStream](https://docs.nats.io/nats-concepts/jetstream) steht, zählt als Beweis.

> [!CAUTION]
> **Grenzen:** NATSForge ist ein lokaler Prototyp. Die Evidence macht Abweichungen am geprüften Stand sichtbar (Gate-/Review-Hash), ist aber **nicht authentifiziert**: keine NATS-Auth, keine Signaturen, kein WORM-Archiv. Ein lokaler Client kann jedes Subject publizieren. Agenten laufen als Host-Prozesse, es gibt keine OS-Sandbox. Für Mehrbenutzer- und Produktivbetrieb ist das nicht geeignet.

[![CI](https://github.com/maatini/NATSForge/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/maatini/NATSForge/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/Python-3.11-blue)
![License: MIT](https://img.shields.io/badge/License-MIT-green)

<p align="center">
  <img src="docs/diagram-pipeline.svg" alt="Pipeline implement: Ticket, Triage, optional Research, Planner, Tester, Builder, Gate, Reviewer. Evidence fließt über NATS JetStream." width="100%">
</p>

**Abnahmeregeln für Merge-Aufträge:** Vor dem Start den Wortlaut prüfen. Im
[Abnahmevertrag v1](docs/TARGET-CONTRACT.md#ticket-formulieren) gilt
jede nicht leere Freitextzeile als Pflichtaussage, auch Überschriften. Ein abschließender JSON-Block
kann explizite Kriterien, Nachweise und Pfadrechte ergänzen. Unklare Docs-Ziele
vor dem Start konkretisieren. Ein Demo-Review ohne echte Kriterienprüfung
reicht nicht zur Freigabe. Alte Aufträge nicht unter neuer Version fortsetzen;
siehe [Betriebsleitfaden](docs/OPERATIONS.md#versionswechsel-und-rücknahme).

## Schnellstart — ohne KI, in wenigen Minuten

Voraussetzungen: Git, [mise](https://mise.jdx.dev/) und Docker mit Compose v2.17+ oder ein lokaler `nats-server`. Die Beispiele verwenden eine POSIX-Shell im Projektverzeichnis. Ohne aktivierte mise-Shell gilt: `python …` als `mise exec -- python …` aufrufen. `.env` nur beim ersten Einrichten kopieren.

```bash
git clone https://github.com/maatini/NATSForge.git
cd NATSForge
mise trust && mise install
mise run install
test -e .env || cp .env.example .env
mise run nats     # NATS JetStream lokal auf 127.0.0.1:4222
```

1. Führe `mise run seed` aus (legt `targets/target` an) und danach den vollständigen [Fake-Lauf](#3-testlauf-ohne-ki); notiere die ausgegebene `taskId`. Dieser Befehl nutzt das Beispielziel und keine Sprachmodelle. Ohne Docker den NATS-Schritt durch `mise run nats:native` in einem eigenen Terminal ersetzen.
2. Mit `mise run ui` den [Monitor](http://127.0.0.1:8765/) öffnen und die Aufgabe anhand ihrer ID suchen. **Changes** zeigt den Diff, **Events** den Stream. Für die Demo ist kein Apply nötig.
3. Für [echte Aufträge](#4-lauf-mit-echtem-modell) den Provider konfigurieren und **New run** oder `mise run run` nutzen. Diese Wege starten keine Fake-Agenten. **Auch `demo` kann kostenpflichtige Modellaufrufe auslösen.**

**Zum Mitnehmen:** [Monitor & mise](docs/cheatsheet.html) · [Projekt verwenden](docs/cheatsheet-verwendung.html) · [Alle Anleitungen und Hinweise zu den Druckfassungen](docs/README.md#spickzettel)

## Wo finde ich was?

| Ich will … | Abschnitt |
| --- | --- |
| Stärken, Grenzen und offene Nachweise beurteilen | [Kritische Projektbewertung: 79/100, Stand `268d23a`](docs/ANALYSE.md) |
| NATSForge im Team vorstellen | [Filmkapitel und passende Folien](docs/video/README.md) |
| in wenigen Minuten ohne KI ausprobieren | [Schnellstart](#schnellstart--ohne-ki-in-wenigen-minuten) |
| Begriffe und Pipeline verstehen | [101 — so funktioniert es](#101--so-funktioniert-es) |
| meinen ersten echten Lauf fahren | [Dein erster Lauf](#dein-erster-lauf) |
| die Monitor-UI bedienen und Läufe steuern | [Monitor-UI](#monitor-ui) |
| ein Ergebnis in mein Repo übernehmen (`--apply`) | [Ergebnis übernehmen](#ergebnis-übernehmen) |
| abgebrochenes Apply zurückrollen oder alte Läufe aufräumen | [Betriebsanleitung](docs/OPERATIONS.md) |
| alle Flags und Umgebungsvariablen nachschlagen | [Flags](#flags) · [Konfiguration](#konfiguration-sandbox-review-apply) |
| wissen, was (noch) nicht geht | [Grenzen & Hinweise](#grenzen--hinweise) · [Isolation im Detail](#isolation-im-detail) |
| Tests fahren, Plattformen und `mise`-Tasks prüfen | [Tests](#tests) · [Plattformen](#plattformen) · [mise-Tasks](#mise-tasks) |
| alles auf Papier (A4) | [Spickzettel im 101-Abschnitt](#101--so-funktioniert-es) · [Projektstruktur](#projektstruktur) |

## 101 — so funktioniert es

NATSForge nimmt eine Aufgabe und lässt sie automatisch bearbeiten. Die Aufgabe steht in einem **Ticket** (eine Markdown-Datei).

Die Triage klassifiziert das Ticket und bestimmt den Ablauf. Beim Standardablauf `implement` folgen optional der Researcher und dann fünf Stufen in getrennten Prozessen:

1. Der **Planner** schreibt einen Plan als Sidecar mit festen Abschnitten (**Task type**, **Architecture**, **Layers**, **Simplicity**, **Steps** — fehlt einer, bricht der Lauf vor dem Tester ab). Kein Code.
2. Der **Tester** schreibt zuerst die Tests. Nur unter den `write_roots` aus `factory.toml` (Default `tests/`). Die Fabrik prüft neue Python-Tests auf offensichtliche widersprüchliche String-Assertions, bevor sie RED ausführt und die Tests sperrt. Testintegritätsverstöße stoppen den Lauf; identische Fehler am unveränderten Changeset beenden weitere Builder-Reparaturen. [Prüfvertrag und Grenzen](docs/superpowers/specs/2026-12-16-test-contract-integrity.md).
3. Der **Builder** schreibt den Code, der die Tests grün macht.
4. Das **Gate** prüft deterministisch: den konfigurierten Testbefehl und den gehashten Änderungsstand (kanonische Pfade + sha256), nicht nur Event-Pfade.
5. Die **Review-Stage** führt zwei unabhängige Modellaufrufe aus: **Code Review** für technische Qualität und **Acceptance Review** für jede bestätigte Anforderung. Beide arbeiten nur lesend, ohne gegenseitige Urteile, auf demselben Gate- und Änderungsstand. Nur zwei gültige positive Urteile mit bestätigten Pflichtkriterien erlauben `passed`. Eine Ablehnung führt zu `rejected`, offene Pflichtkriterien zu `needs_human`; fehlt eine Prüfung oder läuft die Zeit ab, gilt `unavailable`. Das bisherige Reviewer-Turn-Budget wird zwischen beiden aufgeteilt. [Protokoll und Migration](docs/superpowers/specs/2026-12-16-split-review-v1.md).

Die Agenten teilen weder Gedächtnis noch Chat. Gate und Reviewer erhalten keine Ticketdatei. Das Gate erhält Pfadvorgaben und mechanische Prüfwerte, der Reviewer die Kriterien im Wortlaut, den Diff und den letzten Gate-Pass. Die Kriterien können den gesamten Tickettext enthalten.

Die gemeinsame Evidence-Quelle ist **NATS JetStream**, Stream `FACTORY`. Er enthält unter anderem protokollierte Werkzeugaufrufe, Dateiänderungen, Prüfergebnisse und Hashes. Diese Ereignisse dokumentieren den Ablauf; sie ersetzen weder die Dateien noch ein dauerhaftes Archiv.

Am Ende stehen **Gate** (`passed` / `rejected`) und **Review** (`passed` / `rejected` / `needs_human`, ohne gültiges Urteil `unavailable`). Nur ein versiegeltes Review mit `needs_human` wartet auf eine menschliche Entscheidung. Ein erfolgreicher `merge`-Lauf lässt die Änderungen im Worktree und schreibt ein Receipt. Die [Output-Strategien](#strategiekatalog-v3) liefern Plan oder Tests. Mit `--apply` kopiert der Orchestrator genau diesen geprüften Stand nach `--repo` (ohne Commit). Ohne das Flag zeigt die CLI den passenden Befehl für einen freigegebenen und erhaltenen Worktree. Der Exit-Code ist `0` (erfolgreich), `1` (Lauf fehlgeschlagen) oder `2` (Vertragsfehler vor dem Start, siehe „Testlauf ohne KI“ unten).

### Die wichtigen Wörter

| Wort | Einfach gesagt |
| --- | --- |
| Ticket | Deine Aufgabe in einer Markdown-Datei. |
| Orchestrator | Das Steuerprogramm. Es startet die Stufen. |
| Worktree | Eine isolierte Kopie des Projekts. Das Original bleibt unberührt. |
| Triage | Klassifiziert das Ticket und liefert die Grundlage für Strategie und Budgets. |
| Planner | Schreibt den Plan. Kennt das Ticket. Schreibt keinen Code. |
| Tester | Schreibt zuerst die Tests. Nur unter den `write_roots` aus `factory.toml`. |
| Builder | Schreibt den Code in dieser Kopie. Kennt Ticket und Plan. |
| Gate | Deterministische Prüfung von Testbefehl, Changeset, ggf. Tester-Lock, Pfaden und mechanischen Kriterien. |
| Reviewer | Bewertet die Kriterien am geprüften Stand. Ein fehlendes oder ungültiges Urteil führt zu `unavailable`. |
| Researcher | Optional. Einziger Agent mit Web. Schreibt Research als Sidecar. |
| Sidecar | Plan und Research unter `_meta/{taskId}/`. Nicht im git Diff. |
| Repair | Typisierter Gate-Fehler oder belegter Produktfehler im Split-Review: Builder, neues Gate und bei Erfolg ein neues Review-Paar. Gemeinsames Limit `--max-repairs`. |
| NATS JetStream | Der Nachrichten-Speicher. Hier liegt der Beweis. |
| Merge allowed | Freigabe für den versiegelten Stand. Die CLI meldet den lokalen Ausgang einer angeforderten Übernahme separat. |

### Prozess-Policy und Grenzen

Triage, Researcher, Planner, Tester und Builder bekommen die Ticketdatei. Gate und Reviewer erhalten weder Plan noch Research als Eingabe. Ticket, Plan, Research und Repair-Grund erreichen die Agenten in markierten Daten-Blöcken (Fencing) — das kennzeichnet Daten als solche, garantiert aber keine sichere Interpretation durch das Modell; der Repair-Grund ist gefencet, und der Builder bekommt den eingefrorenen Testbefehl zur Selbstprüfung vor Abschluss. Der Reviewer kann zusätzlich mit `Read`/`Glob`/`Grep` den Worktree lesen (`Bash` ist gesperrt). `git commit`, `git push` und `git merge` sind im Builder-Bash blockiert. Das ist **Prozess-Policy, keine OS-Sandbox**: Host-Bash kann weiterhin außerhalb des Worktrees schreiben und das Netz nutzen.

<p align="center">
  <img src="docs/diagram-isolation.svg" alt="Ohne Ticketdatei: Das Gate erhält mechanische Prüfwerte, der Reviewer die Kriterien im Wortlaut." width="100%">
</p>

Plan und Research liegen als Sidecars neben dem Worktree, nicht darin. Die vollständige Grenz-Tabelle steht unter [Isolation im Detail](#isolation-im-detail); das Angreifermodell dazu: [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md).

> **Spickzettel zum Ausdrucken** (für Review und RED die aktuellen HTML-Fassungen wählen): [UI-Nutzung + MISE-Umgebung — PDF](docs/cheatsheet.pdf) · [HTML](docs/cheatsheet.html) (Monitor-UI, `mise run`-Tasks, Ports, Stolperfallen) und [Projekt-Verwendung — PDF](docs/cheatsheet-verwendung.pdf) · [HTML](docs/cheatsheet-verwendung.html) (Projekt initialisieren, Folgetickets anlegen, Fortschritt verfolgen, harte Regeln).

## Dein erster Lauf

Du brauchst:

- [mise](https://mise.jdx.dev/) (legt Python 3.11 und die venv an)
- `git` (Worktrees und Diffs)
- Docker mit Compose v2 (`docker compose`; `--wait` braucht v2.17 oder neuer) **oder** `nats-server` mit JetStream

Linux ist die CI-Referenzplattform. Für macOS und Windows gibt es separate Prüfungen mit unterschiedlichem Umfang, siehe [Plattformen](#plattformen).

### 1. Projekt einrichten

```bash
git clone https://github.com/maatini/NATSForge.git
cd NATSForge
mise trust
mise install
mise run install          # uv pip install -r requirements.txt
test -e .env || cp .env.example .env
mise run doctor           # prüft Python, git, Docker/nats-server
```

Unter Windows kopierst du stattdessen mit `copy .env.example .env` (cmd) oder `Copy-Item .env.example .env` (PowerShell).

### 2. NATS starten

NATS läuft als Docker-Container. Die Compose-Datei `compose.yaml` pinnt das Image, aktiviert JetStream und wartet auf den Healthcheck:

```bash
mise run nats          # docker compose up -d --wait
mise run nats:status   # Container und Health
mise run nats:logs     # optional: Logs folgen, mit Strg+C verlassen
```

Der Container bindet nur `127.0.0.1` (4222 NATS, 8222 Monitoring). Die JetStream-Daten liegen im benannten Volume `natsforge_jetstream`. Docker Desktop, Docker Engine unter Linux und WSL2 verhalten sich gleich.

Nach der Arbeit stoppt `mise run nats:down` den Container und erhält das Volume. **Nicht für den normalen Neustart:** `mise run nats:reset` löscht das Compose-Volume samt Historie.

Ohne Docker in einem eigenen Terminal starten (nicht parallel zum Container auf denselben Ports; separater Datenbestand):

```bash
mise run nats:native   # nats-server -js -m 8222 -sd .nats-store
```

JetStream muss an sein. Fehlt der Stream `FACTORY`, legt der Orchestrator ihn an (Limits-Retention, 30 Tage, max. 500.000 Messages oder 2 GiB, Subject `factory.>`, Duplicate-Window 120s). Ein vorhandener Stream mit anderen Limits bleibt unverändert; der Orchestrator warnt und löscht ihn nicht.
Das zuerst erreichte Limit zählt auch für offene Freigaben. Der Monitor zeigt die tatsächlichen
Grenzen unter **System health**. [Betrieb, Migration, Lasttest](docs/OPERATIONS.md#jetstream).

### 3. Testlauf ohne KI

Das Zielprojekt ist `targets/target`. Dort fehlt `add()`. Das Sample-Ticket verlangt `add(a, b)` plus einen Test. Den unveränderten Ausgangsstand legt `mise run seed` an (nie überschreibend); alternativ dient **New project** im Monitor.

Der Testvertrag gehört ins Zielprojekt. Der eingebaute Python-Standard verwendet `python -m pytest -q` und Tests unter `tests/`. Nach dem Tester prüft ein pytest-Hook die fehlgeschlagenen Tests. Im Gate zählt nur Exit `0`.

Für eigene Projekte siehe [Zielprojekt und Testvertrag](docs/TARGET-CONTRACT.md). **New project** im Monitor legt unter `targets/` ein Gerüst für den gewählten Stack an; Zielbäume sind lokale, gitignorierte Arbeitskopien ([targets/README.md](targets/README.md)). Vor einem Lauf Testbefehl und Werkzeuge prüfen. Weitere Tickets:


- **Go:** [examples/go-invaders.md](examples/go-invaders.md) mit einem unter `targets/` neu angelegten Go-Projekt (**New project**). Die Fabrik-Suite selbst braucht kein Go.

Ohne API-Key, mit den mitgelieferten Fake-Agenten (echter JetStream und Testbefehl, aber simulierte Rollen einschließlich Verifier und Reviewer):

```bash
python -m orchestrator.main \
  --ticket examples/sample_ticket.md \
  --repo targets/target \
  --triage tests/fakes/fake_triage.py \
  --planner tests/fakes/fake_planner.py \
  --tester tests/fakes/fake_tester.py \
  --builder tests/fakes/fake_builder.py \
  --verifier tests/fakes/fake_verifier.py \
  --reviewer tests/fakes/fake_reviewer.py
```

Erwartete Ausgabe (gekürzt, ID und Pfad variieren):

```text
taskId:        e54a8a5f-2f50-45d5-b9fa-49b93e7ee428
gate:          passed
review:        passed
repairs:       0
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
python -m orchestrator.main --ticket examples/sample_ticket.md --repo targets/target
```

Kurzform: `mise run run`.

#### Modelle pro Rolle mit `models.toml` routen (optional)

Für getrennte Primärmodelle von Builder und Reviewer gibt es das
[gemischte Profil](models.mixed.example.toml). Mit
`FACTORY_MODELS=models.mixed.example.toml` lässt es sich ohne Überschreiben
der lokalen Datei auswählen. Es benötigt `DEEPSEEK_API_KEY` und
`OPENROUTER_API_KEY`. Die Triage verwendet DeepSeek Flash mit `medium`.
Der Reviewer startet mit Muse Ember über OpenRouter, die übrigen Rollen
mit DeepSeek Flash. Bei einem erkannten Providerfehler startet die Rolle
einmal eine neue Sitzung beim jeweils anderen Anbieter. Dadurch können
beide Anbieter Ticket- und Projektdaten erhalten und Builder und Reviewer
im Fehlerfall dasselbe Modell verwenden. Ein gesetztes `FACTORY_MODEL_<ROLE>`
umgeht die Providerbindung und den Fallback für diese Rolle.

Ohne Datei bleibt alles wie oben: ein globaler Upstream aus `.env`. Für gemischte Upstreams pro Rolle (z. B. OpenRouter für alle Agenten, DeepSeek als Fallback) `models.example.toml` nach `models.toml` kopieren. Jeder Provider nennt `base_url` und die Env-Variante mit seinem Key (`OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY` in `.env`); jede Rolle bindet `provider` + `model` und optional `fallback_provider` + `fallback_model` + `effort` (`low`|`medium`|`high`|`xhigh`|`max`, das SDK-Denkenbudget pro Stufe). Der Key wandert nie in die TOML-Datei, sondern wird dem SDK-Prozess der Rolle als `ANTHROPIC_API_KEY` injiziert. Das Muster in `models.example.toml` routet alle sechs LLM-Rollen (inkl. Triage) auf OpenRouter (`meta/muse-ember-1.1:free`, Anthropic-kompatible API unter `https://openrouter.ai/api`) mit DeepSeek (`deepseek-flash`) als Fallback in einer neuen SDK-Sitzung. Reihenfolge: `FACTORY_MODEL_<ROLE>` schlägt die TOML-Datei, diese schlägt `FACTORY_MODEL`; für `effort` gilt analog `FACTORY_EFFORT_<ROLE>` > TOML > `FACTORY_EFFORT` (ein ungültiger Wert bricht den Start ab). Pfad per `FACTORY_MODELS` setzbar (Default `./models.toml`); eine ungültige Datei bricht den Start mit Fehler ab statt still den falschen Upstream zu nutzen. `factory.agent.started` publiziert `model`, `provider` und `effort`.

Das Gate braucht keinen Key. Triage, Planner, Tester, Builder und der Live-Reviewer benötigen einen konfigurierten Anbieter, bei aktivierter Recherche auch der Researcher.

**Review-Modus:** Für `implement`, `docs` und `refactor` mit Abnahmevertrag gilt auch bei `--review-mode demo`: Mit konfiguriertem Reviewer-Key wird ein Live-Review versucht, ohne Key folgt `unavailable` (Exit `1`). Nur beim separaten Reviewer-Aufruf ohne Vertrag und ohne Key kann `demo` ein simuliertes `passed` liefern. Das reicht nicht für eine Vertragsfreigabe. Für einen modellfreien Lauf ausschließlich [Schritt 3](#3-testlauf-ohne-ki) nutzen.

Researcher läuft automatisch, wenn die Triage-Klassifikation `needsResearch` setzt (`--research-mode auto`, Default); `--research-mode on` schaltet ihn immer an, `off` immer aus (`research-only` ausgenommen). `--researcher` wählt weiterhin das Modul (ohne Wert: `agents.researcher`) und setzt ohne explizites `--research-mode` den Modus auf `on`.

### 5. Die Event-Kette anschauen

<p align="center">
  <img src="docs/diagram-events.svg" alt="Event-Kette auf Stream FACTORY von created über plan, gate und review bis completed." width="100%">
</p>

```bash
TASK_ID='hier-die-ausgegebene-ID-einsetzen'
mise run monitor -- --task-id "$TASK_ID"           # vorhandene Events
mise run monitor -- --task-id "$TASK_ID" --json    # ein JSON-Objekt pro Zeile
mise run monitor -- --task-id "$TASK_ID" --live    # bis factory.task.completed
```

`--live` endet beim Abschluss-Event. Spätere Human-Entscheidungen mit einem neuen Replay oder im Monitor ansehen. Ohne Abschluss-Event mit Strg+C beenden.

Dieselbe Event-Kette im Browser, localhost only:

```bash
mise run ui
# http://127.0.0.1:8765/  — Task-Liste, Detail, Live-SSE
# Port: MONITOR_PORT (default 8765). Bind immer 127.0.0.1.
```

Neue Läufe starten, Fortschritt und Stufen live verfolgen, Human-Entscheidungen treffen — das alles steht im nächsten Abschnitt [Monitor-UI](#monitor-ui).

## Monitor-UI

Die UI liest JetStream `FACTORY` (plus Ticket/Plan/Research, wenn die Dateien noch da sind). Die normale Beweiskette bleibt unverändert. Zusätzlich legt **New project** ein neues Ziel unter `targets/` an (Name und Stack); **New run** startet Läufe nur in vorhandenen Projekten aus der Allowlist: Ticket-Markdown einfügen oder aus einer Datei laden, Repo wählen, Review-Modus wählen und bei Bedarf **Advanced options** (Strategie, Research, Max Turns und Timeout) öffnen. Auch bei **demo** können alle Modellrollen live laufen. Die UI schreibt das Ticket nach `{worktree-root}/_tickets` und veröffentlicht `factory.command.requested`. Prozessausgabe landet in `{worktree-root}/_runs/<taskId>.log` und ist auf der Task-Seite unter **Console** (durchsuchbarer letzter Logabschnitt) sichtbar. Erlaubte Repos sind die Verzeichnisse unter `targets/` plus optional `FACTORY_UI_REPOS` (pfadgetrennte Liste).

Zwei Betriebsarten stehen zur Wahl:

- **Subprocess (Default):** Die UI startet `python -m orchestrator.main` selbst, maximal drei parallel. Gut für den Einzelplatz und schnelle Demos.
- **Queue:** Die UI spawnt keinen Prozess mehr. Ein separater Worker konsumiert `factory.command.requested` über den dauerhaften JetStream-Consumer `orchestrator-worker` und startet die Läufe. Die UI zeigt den Lauf als `queued`, bis `factory.task.created` auf dem Stream liegt; PID, Status und Exit-Code kommen aus dem Run-Register. Der Worker dedupliziert über die Command-`eventId` und vorhandene `task.created`-Events und ackt ein Command erst nach `factory.task.created`; abgelehnte Commands werden als `factory.command.rejected` mit `source: worker` protokolliert.

```bash
mise run worker      # Terminal 1: durabler Consumer
mise run ui:queue    # Terminal 2: UI im Queue-Modus
```

UI und Worker müssen denselben Server, dieselbe Repo-Auswahl und dieselben lokalen Arbeitsverzeichnisse sehen. Nicht gleichzeitig Subprocess- und Queue-Betrieb für dieselben Aufträge nutzen. Das Anlegen eines Zielgerüsts und ein bestätigtes Apply schreiben lokal. Die Pipeline arbeitet ansonsten im eigenen Worktree.

**System health · FACTORY** zeigt Stream-Belegung, älteste Nachricht, lokalen Index, Verzögerung vor dem Abgleich und Messzeiten. Die Historie zeigt standardmäßig 50 Einträge je Seite. Bei **Incomplete evidence** keine Freigabe aus der verbleibenden Historie ableiten. [Diagnose und Migration](docs/OPERATIONS.md#jetstream) · [Bedienung von Events und Filtern](docs/MONITOR.md).

<details>
<summary><b>Steuerung, Human-in-the-Loop, Benachrichtigungen und Stufen-Historie im Detail anzeigen</b></summary>

Die Run console steuert den Lauf: **Pause** und **Resume** schicken `SIGSTOP`/`SIGCONT` an die Prozessgruppe, **Cancel** sendet `SIGTERM` und nach fünf Sekunden `SIGKILL`. Beim `SIGTERM` beendet der Orchestrator zuerst die von ihm gestarteten Agenten- und Test-Prozessgruppen, damit keine Waisen zurückbleiben. Jede Aktion wird als `factory.task.paused`, `factory.task.resumed` bzw. `factory.task.cancelled` protokolliert. **Repair as new run** startet denselben Tickettext als neuen Lauf mit `--repair-reason` und `--repair-of`; der Orchestrator veröffentlicht `factory.repair.started` (mit `manual: true`) und gibt die Begründung an den ersten Builder-Versuch weiter. **Delete** (nur abgeschlossene oder abgebrochene Läufe) purgt die JetStream-Evidence der Task-ID, leert den Monitor-Index sofort und entfernt lokale Artefakte (`_runs`, `_tickets`, `_meta`, Worktree); ein bereits angewendetes Receipt im Ziel-Repo bleibt. Das Run-Register `{worktree-root}/_runs/<taskId>.json` hält Status, PID, Ticket, Repo und Log-Pfad über einen UI-Neustart hinweg und markiert verwaiste Läufe als `lost`; es ist Betriebszustand, keine Evidence.

**Run overview** trennt aktive und wartende Läufe von der Historie. Sidebar und Kennzahlen filtern nach Status. Repository, Zeitraum, Sortierung, Suchbegriff und die konkrete Fehlergruppe sind über die URL teilbar. Die Zähler beziehen sich auf die im EventIndex vorhandenen Läufe im gewählten Suchbereich. **System**, **Light** oder **Dark** wechselt das lokale Farbschema.

| Ansicht | Inhalt |
| --- | --- |
| Overview | Pipeline, Dauer je Versuch, Fehlergrund und Laufkontext. Die Prozentzahl beschreibt Stufen, keine Restzeit. |
| Activity | Stufenkarten mit filtrierbaren Aktivitäten. Ein Klick auf eine Stufe der Pipeline öffnet direkt deren Karte. |
| Changes | Worktree-Diff als Unified oder Split, Dateisuche, Statusfilter und Apply-Checkliste. |
| Test results | Tester- und Gate-Versuche mit Links zu aufgezeichneten Ausgaben. |
| Sources | Ticket, Plan und Research, sofern noch vorhanden. |
| Events | Rohe Ereignisse mit Suche und Fehlerfilter. |
| Console | Bei registrierten Läufen: Logauszug, verfügbare Aktionen und Link zum Ursprung eines Reparaturlaufs. |

**Checks passed** allein bestätigt keine Übernahme. Unter **Changes** zuerst Ziel und versiegelten Stand prüfen und **Dry run** ausführen. **Apply** schreibt erst nach Bestätigung über `orchestrator.apply` in das aufgezeichnete `--repo`. Bei abweichendem Worktree oder **Recovery required** bleiben die Schaltflächen gesperrt. Siehe [Betriebsanleitung](docs/OPERATIONS.md).

**Human-in-the-Loop:** Bei `needs_human` und gültigem Siegel erscheint auf der Detailseite eine Sektion **Human decision** mit dem Reviewer-Grund und einem Formular für **Approve** oder **Reject** samt Pflicht-Begründung. Der Reviewer berechnet den Hash des Worktrees und vergleicht ihn mit dem letzten `gate.passed`; der Orchestrator prüft die Gleichheit erneut und versiegelt den Stand bereits bei `needs_human` (`factory.run.sealed` mit `awaitingHuman: true`), kopiert aber nichts. Die Entscheidung wird als `factory.human.decision` (Agent `human`) protokolliert und nennt das Review-Event sowie den Changeset-Hash. Das Receipt hält Gate- und Review-Hash (`changesetHash`, `reviewChangesetHash`). Apply bleibt receipt-gebunden: Es akzeptiert ein `needs_human`-Receipt nur mit einer dazu passenden, genehmigenden Entscheidung; eine abweichende Bindung wird abgelehnt.

**Notifications:** `mise run notify` startet einen durablen Consumer `factory-notifier`, der `gate.*`, `review.*` und `factory.human.decision` als Desktop-, Webhook- und Log-Nachricht ausgibt. Der Webhook ist opt-in über `FACTORY_NOTIFY_WEBHOOK`; der Consumer schreibt nur in den Stream-Konsum, nie in Worktrees oder Repos.

Die Detailseite zeigt zusätzlich eine abgeleitete Stufen-Historie statt nur einer flachen Event-Liste. Jede Stufe bekommt eine Karte mit vier Blöcken:

| Block | Zeigt |
| --- | --- |
| Order | welcher Plan, welches Ticket, welche Research-Vorlage die Stufe erhalten hat |
| Work | die Tool-Aufrufe und Dateiänderungen in Stream-Reihenfolge, als Satz gelesen |
| Artifacts | Pfad, Diff-Größe und Diff-Hash jeder Dateiänderung |
| Result | Status, Gate-/Review-Entscheidung, vollständiger Begründungstext und die volle Test-/Agenten-/Reviewer-Ausgabe als aufklappbares Artefakt mit SHA-256 |

Während eines Laufs kommen Events per SSE. Die Seite fasst Aktualisierungen der betroffenen Ansichten zusammen. Als Rückfall aktualisieren sichtbare Seiten die Zusammenfassung alle 8, die Stufen alle 30 und Quellen sowie Änderungen alle 60 Sekunden. Die aktive Prozesskonsole und das Dashboard aktualisieren alle 6 Sekunden. Nach Abschluss oder Abbruch wird der Endstand abgerufen. Die UI bleibt eine Projektion: Die Tabs und Filter erzeugen keine eigenen Evidence-Daten.

</details>

### Beispiel: die Event-Kette eines Laufs

<details>
<summary><b>Beispiel-Events und JSON-Format anzeigen</b></summary>

```text
factory.task.created       agent=orchestrator
factory.triage.assessed    agent=triage
factory.triage.decided     agent=orchestrator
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
factory.run.sealed         agent=orchestrator
factory.task.completed     agent=orchestrator
```

Gekürzte Auswahl eines erfolgreichen `implement`-Laufs. Maßgeblich ist `type` im JSON. Zum Beispiel wird `factory.agent.started` für Task `abc` auf `factory.abc.agent.started` übertragen. Nur `factory.command.requested` bleibt regulär global. Beispiel für das JSON-Format:

```json
{
  "eventId": "bb40d9c1-46d4-4e31-a8c2-01d2b6a9f310",
  "schemaVersion": 2,
  "taskId": "e54a8a5f-2f50-45d5-b9fa-49b93e7ee428",
  "agentId": "builder",
  "timestamp": "2026-12-05T10:33:27.729792+00:00",
  "type": "factory.agent.started",
  "payload": {}
}
```

</details>

## Flags

<details>
<summary><b>Alle Orchestrator-Flags anzeigen</b></summary>

| Flag | Bedeutung |
| --- | --- |
| `--ticket` | Pfad zum Ticket (Markdown) |
| `--repo` | Git-Repo oder Verzeichnis, aus dem der Worktree entsteht (Default `targets/target`) |
| `--nats-url` | Default `nats://127.0.0.1:4222` bzw. `NATS_URL` |
| `--max-turns` | Optionaler Operator-Wert (Untergrenze pro Stufe). Ohne Wert leitet die Triage-Klassifikation die Budgets aus der Aufwand-Klasse ab (`lean`/`standard`/`thorough`); Env `FACTORY_MAX_TURNS` wirkt als gesetzter Wert |
| `--timeout` | Timeout **pro Stufe** in Sekunden, auch Repair-Builder. Optional; ohne Wert Faktor der Aufwand-Klasse auf 600 s (0,5× / 1× / 1,5×) |
| `--cleanup` | Nach bestätigtem Abschluss verwerfen; Lieferdateien, offene Entscheidungen und Recovery behalten. Kein späteres Apply nach Löschung. |
| `--apply` | Nach `gate: passed` und `review: passed` den **versiegelten** Stand (Receipt) nach `--repo` kopieren |
| `--review-mode` | `strict` (Default, `FACTORY_REVIEW_MODE`) oder `demo`. Mit Abnahmevertrag kein simuliertes Review. |
| `--planner` | Default `agents.planner` |
| `--tester` | Default `agents.tester` |
| `--builder` | Default `agents.builder` |
| `--verifier` | Default `agents.verifier` (das Gate) |
| `--reviewer` | Default `agents.reviewer` |
| `--triage` | Triage-Agent (Modul oder Pfad). Default `agents.triage` |
| `--research-mode` | `auto` (Default, folgt der Klassifikation), `on` immer, `off` nie (außer `research-only`) |
| `--researcher` | Optional. Ohne Wert: `agents.researcher`. Ohne expliziten Modus aktiviert das Flag Research |
| `--repair-of` | Task-ID, die dieser Lauf als manueller Repair fortsetzt (UI: *Repair as new run*) |
| `--repair-reason` | Menschliche Begründung; startet den ersten Builder-Versuch mit diesem Grund |
| `--task-id` | Vorab vergebene Task-ID (die Monitor-UI kennt sie schon vor dem Start) |
| `--worktree-root` | Ablage der Worktrees. Default `$FACTORY_WORKTREE_ROOT` bzw. `.factory-worktrees/` |
| `--max-repairs` | Gemeinsame Zusatzversuche für Gate- und Review-Reparaturen. Optional; ohne Wert aus der Aufwand-Klasse (1/2/3) bzw. `FACTORY_MAX_REPAIRS` |
| `--strategy` | Operator-Override: `auto` (Default — der Triage-Agent klassifiziert) oder eine Katalog-ID (`implement`, `docs`, `research-only`, `refactor`, `test-only`, `reject`). Ein expliziter Hint gewinnt immer den Workflow; die Klassifikation und ihre Budgets werden trotzdem als Evidence gespeichert. `reject` ist kein üblicher Operator-Wert |

### Autonome Klassifikation (Katalog v3)

Bevor Researcher oder Planner Turns verbrauchen, läuft der **Triage-Agent** (`agents/triage.py`, erste Stage jeder ausführbaren Strategie). Er klassifiziert das Ticket read-only und schreibt einen strukturierten Record nach `_meta/{taskId}/triage.json`; die Pipeline validiert ihn mechanisch gegen geschlossene Enums und Repo-Signale (`orchestrator/classification.py`), leitet Workflow und Aufwand ab und rendert den Decision Record nach `_meta/{taskId}/architecture.md`. Die deterministische Preflight-Triage (Schicht 0) bleibt unverändert davor und besitzt die harten Rejects. Der Planner wählt keine Strategie mehr: Er übernimmt `task_class:` (artifactType) und `architecture:` (shape) aus der Klassifikation im Plan; Abweichungen sind Plan-Schema-Fehler. Aus der Triage bekommt der Reviewer nur die Architekturform, nicht die Triage-Datei. Die Abnahmekriterien stammen aus dem Ticket.

Beispiel-Record (Auszug aus `triage.json`):

```json
{
  "workIntent": "implement",
  "artifactType": "web-app",
  "scope": "medium",
  "risk": "medium",
  "confidence": "high",
  "needsResearch": true,
  "researchReason": "HTMX partials pattern in this repo is undocumented",
  "rationale": "New dashboard view on the existing FastAPI app; checkable acceptance via the target test command.",
  "architecture": {
    "shape": "modular-monolith",
    "layout": "single-repo",
    "organization": "layered",
    "alternatives": ["vertical-slice"],
    "rationale": "The app is one deployable; a vertical slice would split the shared session domain."
  }
}
```

Aus dem Record leitet die Pipeline deterministisch ab:

- Der **Workflow** folgt der Katalog-ID aus `workIntent`. Bei `reject` oder `confidence: low` beendet die Triage den Lauf mit `needs_human`. Das Ticket präzisieren und mit neuer Task-ID starten.
- **Aufwandsklasse**. Hohes Risiko, großer Umfang oder eine neue Web-App bzw. ein neuer Service ab mittlerem Umfang führen zu `thorough`. Kleine oder triviale Aufgaben mit niedrigem Risiko erhalten `lean`, die übrigen `standard`.
- **Denkbudget**. Nach der Triage gilt bei `lean` mindestens `medium` und bei `thorough` mindestens `high`. Höhere Rollenwerte bleiben erhalten. Bei `standard` und für die Triage selbst gilt der konfigurierte Wert oder der SDK-Standard.
- **Laufzeit**. Die Klassen `lean`, `standard` und `thorough` erlauben je Stufe 300, 600 bzw. 900 Sekunden und insgesamt 1, 2 bzw. 3 Reparaturrunden. `--timeout` und `--max-repairs` ersetzen diese Werte. `--max-turns` kann die Mindestzahl der Turns pro Rolle erhöhen. Für `standard` sind es nach der Triage 30 für Researcher, je 20 für Planner, Tester und Builder sowie 12 für Reviewer.
- **Researcher** läuft erst nach der Triage. `auto` folgt `needsResearch`, `on` erzwingt die Recherche und `off` unterdrückt die optionale Recherche. Bei `research-only` läuft sie immer genau einmal. Auch `--researcher` ohne Modus wartet auf die Triage.

Validierungsregeln (fail-closed, ein Retry für den Agenten): `microservices` braucht Alternativen + Scope ≥ medium; neue Shape auf nicht-leerem Baum braucht Alternativen; `existing-tree` braucht einen nicht-leeren Baum; `monorepo` + `existing-tree` ist verboten; `refactor` braucht Bestandssuite; `test-only` braucht Write-Roots; `research-only` braucht `needsResearch`.

Events: `factory.triage.assessed` (Agent-Report), `factory.triage.decided` mit `source: triage-agent` und `classification`-Summary; `factory.task.completed` trägt `classification`, `effortClass`, `architectureShape`.

### Strategiekatalog (v3)

Der geschlossene Katalog in `orchestrator/strategies.py` (`CATALOG_VERSION = 3`) legt Stages, Gate-Modus und Terminal fest. Jede ausführbare Strategie beginnt mit der `triage`-Stage. Die Klassifikation schlägt jeden Workflow vor (inkl. `docs`/`research-only`/`refactor`/`test-only`); der Operator-Override gewinnt.

| Strategie | Stages | Gate | Terminal | `--apply` |
| --- | --- | --- | --- | --- |
| `implement` | Triage, Research (?), Plan, Test, Build+Gate, Review, Sealed | Tester-RED + Tester-Lock | `merge` | erlaubt |
| `docs` | Triage, Research (?), Plan, Build+Gate, Review, Sealed | Contract-Befehl grün und Dokumentationspfade geprüft, kein Lock | `merge` | erlaubt |
| `refactor` | Triage, Research (?), Plan, Build+Gate, Review, Sealed | Baseline: Bestandssuite grün vor dem Builder + Baseline-Lock (`baseline.lock.json`) | `merge` | erlaubt |
| `research-only` | Triage, Research, Plan | keins | `output` | verboten |
| `test-only` | Triage, Research (?), Plan, Test | keins — bestätigtes RED ist der Erfolg | `output` | verboten |
| `reject` | — | — | `reject` | verboten |

Bei `docs` erlaubt das Gate `README.md` im Projektstamm sowie Markdown-Dateien
(`.md`) unter `docs/`. Es prüft auch Löschungen und beide Seiten einer Umbenennung.
Symlinks und Produktivcode sind ausgeschlossen. Nennt das Ticket einen einzelnen
Markdown-Pfad oder die README, gilt nur dieser Pfad. Mehrere unterschiedliche
Pfade, unzulässige Markdown-Pfade oder eine erkennbare Einschränkung wie `nur`
ohne konkreten Pfad führen zur Klärung. Bei mehreren Dateien den Auftrag aufteilen.
Das ist eine konservative Pfadregel, kein vollständiges Verständnis von Freitext.
Der Umfang gehört zum gespeicherten Auftrag; alte `docs`-Checkpoints ohne Bindung
benötigen einen Neustart mit neuer Task-ID.

Bei `refactor` ohne Lock-Schutz (`write_roots` auf `"."` gesetzt, was den ganzen Baum einfrieren würde) fehlt der Baseline-Lock; dann schützt nur die Reviewer-Checkliste. Mit explizitem Output-Hint + `--apply` endet der Start mit Exit `2`; klassifiziert die Triage einen Output-Workflow, wird Apply mit Evidence geräumt. Wegen des Katalog-Bumps auf v3 fallen v2-Checkpoints fail-closed (`StateError` beim Resume), ebenso Checkpoints hinter der Triage-Stage ohne gespeicherte Klassifikation — betroffene Läufe müssen neu gestartet werden.

### Ergebnis eines Laufs

| Befund | CLI-Exit | Merge allowed | Bedeutung |
|---|---:|---|---|
| Recherche und Plan oder Tests und Lock vollständig | 0 | no | Output prüfen. Es gibt keinen Apply-Schritt. |
| Output fehlt, Prozessfehler oder Ablehnung durch Preflight, Gate oder Review | 1 | no | Grund und letzte Stufe prüfen. |
| Triage mit `needs_human` | 1 | no | Ticket oder Ziel anhand des Grunds korrigieren und mit neuer Task-ID starten. Der Monitor bietet keine Freigabe an. |
| Prozess abgebrochen | prozessabhängig | keine Freigabe | Abbruch im Monitor prüfen. |
| Gate und Review bestanden, Siegel fehlt oder ist ungültig | 1 | no | Die Nachweise reichen für eine Übernahme nicht aus. |
| Versiegeltes Review mit `needs_human` | 1 | pending | Bei passendem lokalem Receipt im Monitor über den konkreten Änderungsstand entscheiden. |
| Freigegeben, kein Apply angefordert | 0 | yes | Bei erhaltenem Worktree später übernehmbar. |
| Freigegeben, Apply fehlgeschlagen | 1 | yes | Freigabe bleibt erhalten. Ursache vor dem nächsten Versuch klären. |
| Freigegeben und erfolgreich übernommen | 0 | yes | Die CLI meldet die Anzahl der kopierten oder gelöschten Dateien. |
| Explizite Output-Strategie mit `--apply` | 2 | keine Freigabe | Ungültiger Aufruf vor dem Start. |

Bei einer Triage-Eskalation hält der Lauf vor der Recherche an. Ein späteres menschliches Urteil ändert die ursprüngliche CLI-Ausgabe nicht. `factory.task.completed` allein belegt weder einen vollständigen Output noch eine Dateiübernahme. `--cleanup` behält Ausgaben und offene Entscheidungen (`cleanup deferred`); nach tatsächlicher Löschung ist kein späteres Apply möglich. Für eine spätere Prüfung oder Übernahme den Lauf ohne dieses Flag starten.

</details>

## Ergebnis übernehmen

Ein versiegelter Lauf behält seinen Worktree und schreibt `_meta/{taskId}/receipt.json` (Hash des Changesets, Gate-/Review-Hash, Gate-/Review-Event-IDs, Baseline). `--apply` kopiert **nur** diesen versiegelten Stand nach `--repo`:

```bash
python -m orchestrator.main --ticket examples/sample_ticket.md --repo targets/target --apply
```

Der Apply-Schritt läuft nur nach `gate: passed` und `review: passed`; bei Reject oder `unavailable` bleibt das Ziel unverändert. Bei `needs_human` wird der Stand zwar versiegelt, aber erst nach einer genehmigenden menschlichen Entscheidung im Monitor angewendet. Unmittelbar vor dem Kopieren wird der Hash erneut geprüft. Veränderte Worktree-Dateien, fehlende Prüfergebnisse, Konflikte im Ziel gegenüber der Baseline und Symlink-Escape führen zum Abbruch ohne Kopie. Übernommen werden Schreibungen und Löschungen aus `git status`; ignorierte Build-Ausgaben nicht. Das Ziel bleibt uncommitted.

Für einen bereits beendeten Lauf sind `--task-id` oder `--receipt` Pflicht:

```bash
TASK_ID='hier-die-ausgegebene-ID-einsetzen'
WT="${FACTORY_WORKTREE_ROOT:-.factory-worktrees}"
python -m orchestrator.apply --worktree "$WT/$TASK_ID" --repo targets/target --task-id "$TASK_ID" --dry-run
# Erst nach Prüfung, für dieses Beispielziel:
python -m orchestrator.apply --worktree "$WT/$TASK_ID" --repo targets/target --receipt "$WT/_meta/$TASK_ID/receipt.json"
```

**[Betriebsanleitung für Recovery und Cleanup](docs/OPERATIONS.md)**: Ein Receipt allein reicht nicht für ein späteres Apply; den Worktree ebenfalls aufbewahren.

Apply ist eine Kopie, kein git merge. Staging unter `{ziel}/.factory-apply-staging/{taskId}/` arbeitet mit Journal und Backups: Ein Absturz hinterlässt ein Journal, das `python -m orchestrator.apply --recover <taskId> --repo <ziel>` auf den vorherigen Stand zurückrollt (nicht crash-atomar über viele Dateien, aber wiederherstellbar). Ein `needs_human`-Receipt lässt sich nicht über die Standalone-CLI anwenden: Die Freigabe ist an Review-Event und Changeset-Hash gebunden und wird nur im Monitor aus den Stream-Events gelesen.

Der Testbefehl muss nach dem Tester regulär enden und einen Fehler gemäß [Testvertrag](docs/TARGET-CONTRACT.md) melden. Ein Timeout, ein Startfehler oder ein Signalabbruch sperrt den Builder. Der Python-Standard verlangt einen nachgewiesenen fehlgeschlagenen neuen Test (Exit `1`). Exit `2` zählt nur, wenn die Sammlung ausschließlich am direkten Import eines fehlenden Symbols aus einem vorhandenen lokalen Modul in neuen Tests scheitert.

[Recovery v2](docs/superpowers/specs/2026-12-16-recovery-v2.md) erlaubt erneute
Builder-Versuche nur nach einem belegten fachlichen Gate-Fehler oder bei `implement`
nach einem eindeutig gebundenen Produktbefund im Split-Review. Eine Ablehnung allein
reicht nicht. `--max-repairs 0` sperrt beide Rückläufe. Widersprüchliche Tests
stoppen vor dem orchestrierten RED; es gibt keine automatische Testkorrektur.
Neue Aufträge erfordern Checkpoints mit `order.version = 4`. `Handoff` nennt
Prüfergebnisse, Stoppgrund und nächsten Schritt. Bei unterbrochener
Reservierung keine automatische Wiederholung: [Betriebsanleitung](docs/OPERATIONS.md#recovery-v2).

Das Gate prüft den Worktree deterministisch. Für die fachliche Abnahme erhält der Reviewer die Kriterien und den Diff. Aus dem JetStream-Replay übernimmt der Reviewer mit Abnahmevertrag nur das letzte `factory.gate.passed` in den Modellkontext.

## Isolation im Detail

<details>
<summary><b>Isolations-Grenzen, Gate- und Review-Bindung im Detail anzeigen</b></summary>

Das ist **Prozess-Policy**, keine vollständige Sandbox. Details und Grenzen: [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md).

| Grenze | Umsetzung |
| --- | --- |
| Dateisystem | Builder-`Write`/`Edit` nur im git worktree; Tester nur unter `write_roots` (Default `tests/`). Danach sperrt der Tester-Lock diese Dateien für den Builder. Host-Bash kann trotzdem außerhalb schreiben — siehe Threat Model. |
| Sidecar | Plan und Research unter `{worktree_root}/_meta/{taskId}/`. Nicht im git Diff, nicht im Gate. Ticket-Sidecars nur aus `{worktree_root}`, `FACTORY_ROOT/examples` und `FACTORY_TICKET_ROOTS`. |
| Prozesse | Orchestrator startet jede Stufe in einer neuen Session. Timeout killt die Prozessgruppe. Env-Allowlist; `AWS_*`, `GITHUB_TOKEN`, `SSH_AUTH_SOCK` entfallen. |
| Testbefehl | Default `FACTORY_SANDBOX=process`. Opt-in `FACTORY_SANDBOX=docker`: nur der Testbefehl in `docker run --network=none` mit Worktree-Mount. Agenten bleiben auf dem Host. |
| Kontext | Gate und Reviewer haben kein `--ticket`, kein `--plan`, kein `--research`. Der Reviewer sieht den Wortlaut der Kriterien; `Read`/`Glob`/`Grep` sind auf den Worktree begrenzt, `Bash` ist gesperrt. |
| Evidence | Stream `FACTORY` ist ein lokales Best-Effort-Log (LIMITS, discard old, **kein Auth, keine Signatur**, kein WORM). Publish mit `Nats-Msg-Id` = `eventId`. |
| Evidence-Subjects | Neue Events unter `factory.<taskId>.<typ-ohne-factory-Präfix>`; `type` im Payload bleibt autoritativ. Verifier, Reviewer und Orchestrator replayen nur `factory.<taskId>.>`; Alt-Events unter globalen Subjects nur als Fallback, wenn keine gescopten Events existieren. `factory.command.requested` bleibt global. |
| Gate | Deterministisch: Testbefehl grün, Changeset-Hash stimmt, Tester-Lock intakt. Kein LLM. Leere pytest-Collection (Exit `5`) ist im Python-Default kein Gate-Pass. |
| Ignorierte Dateien | `git status --ignored=matching`: jede nicht-ephemere ignorierte Datei führt zu `gate.rejected`, außer `[gate].ignored_allow`-Mustern (z. B. `target/` bei Spring). `snapshot_changes` bleibt unverändert; ignorierte Dateien sind nicht im Changeset. |
| Reviewer | Letzte Zeile: JSON mit `verdict`, `reason`, `changesetHash` und bei `passed` oder `needs_human` mit `results` für alle Kriterien. Der Hash muss dem Gate-Pass entsprechen. Der Diff wird auf 256 Ki Zeichen begrenzt (Kopf und Ende). [Entscheidungsregeln](docs/MONITOR.md#review-mit-abnahmevertrag) |
| Review-Bindung | Der Orchestrator prüft den Review-Hash gegen den letzten Gate-Hash und schreibt beide ins Receipt (`changesetHash`, `reviewChangesetHash`). Apply lehnt Receipts ohne `reviewChangesetHash` oder mit abweichendem Hash ab. |
| Monitor | Ticket-Sidecar nur aus erlaubten Wurzeln; `TrustedHostMiddleware` prüft `FACTORY_ALLOWED_HOSTS` gegen DNS-Rebinding. Die Prozess-Tokens an Apply-/Command-/Control-Endpunkten sind CSRF-Schutz, keine Authentifizierung. |
| Resume | Der [versionierte Checkpoint](docs/OPERATIONS.md#einen-unterbrochenen-auftrag-fortsetzen) bindet Auftrag, Rollenbudgets, Dateien und Event-Historie. Ausgelassene Optionen bleiben erhalten. Offene Abschlüsse werden vor einer weiteren Stufe mit JetStream abgeglichen. Altstände ohne Auftragsbindung erfordern eine neue Task-ID. |
| Apply | An die Receipt des Laufs gebunden. `reviewChangesetHash` ist Pflicht; Hash, Konflikte und Symlinks werden vor der Kopie geprüft. Ein `needs_human`-Receipt braucht zusätzlich eine passende `factory.human.decision` (approved, gleicher Changeset-Hash, gleiches Review-Event). Kein git merge; Apply ist journaliert und per `--recover` zurückrollbar, aber nicht crash-atomar über viele Dateien. |

Design: [docs/superpowers/specs/2026-12-05-multi-agent-pipeline-design.md](docs/superpowers/specs/2026-12-05-multi-agent-pipeline-design.md), Hardening: [docs/superpowers/specs/2026-12-06-hardening-design.md](docs/superpowers/specs/2026-12-06-hardening-design.md).

</details>

## Konfiguration (Sandbox, Review, Apply)

<details>
<summary><b>Alle Umgebungsvariablen und Apply-/Notify-Flags anzeigen</b></summary>

Die CLI-Flags des Orchestrators stehen unter [Flags](#flags); diese Tabelle listet die Umgebungsvariablen sowie die Flags der Notify- und Apply-CLIs.

| Variable / Flag | Default | Bedeutung |
| --- | --- | --- |
| `NATS_URL` | `nats://127.0.0.1:4222` | Gleicher Server in allen Prozessen |
| `FACTORY_STREAM_MAX_MSGS` / `FACTORY_STREAM_MAX_BYTES` / `FACTORY_STREAM_MAX_AGE_DAYS` | 500000 / 2147483648 / 30 | Bei Neuanlage; [Migration bestehender Streams](docs/OPERATIONS.md#konfiguration-und-migration) |
| `FACTORY_REPLAY_BATCH` | 256 | Nachrichten pro Pull, maximal 4096 |
| `FACTORY_MONITOR_EVENT_CACHE_TASKS` / `FACTORY_MONITOR_HISTORY_PAGE_SIZE` | 100 / 50 | Abgeschlossene Läufe im Cache / Historie je Seite (max. 1000) |
| `ANTHROPIC_API_KEY` | — (in `.env`) | Key für Live-Läufe (SDK-Name, auch für DeepSeek). Ohne Key nur Fake-Agenten (Schritt 3 unter *Dein erster Lauf*) |
| `ANTHROPIC_BASE_URL` | — | Optionaler Upstream-Endpunkt der Anthropic-kompatiblen API (siehe `.env.example`) |
| `FACTORY_MODEL` | `deepseek-flash` | Default-Modell DeepSeek V4.1 Flash über die Anthropic-kompatible API |
| `FACTORY_MODEL_<ROLE>` | `FACTORY_MODEL` | Optional pro Rolle (`TRIAGE`, `RESEARCHER`, `PLANNER`, `TESTER`, `BUILDER`, `REVIEWER`); Fallback ist `FACTORY_MODEL` |
| `FACTORY_MODELS` | `./models.toml` | Pfad zur Modell-Routing-Datei (siehe `models.example.toml`); ohne Datei bleibt die `.env`-Konfiguration maßgeblich |
| `FACTORY_EFFORT` / `FACTORY_EFFORT_<ROLE>` | — (SDK-Default) | Denkbudget pro Stufe oder pro Rolle (`low`\|`medium`\|`high`\|`xhigh`\|`max`); TOML-`effort` schlägt `FACTORY_EFFORT`, Rolle schlägt beides |
| `FACTORY_MAX_TURNS` | _(leer)_ | Schritt-Limit pro Stufe (`--max-turns`); ohne Wert leitet die Triage-Klassifikation die Budgets ab, gesetzte Werte wirken als Untergrenze der Rollen-Fußböden (triage 12 / researcher 30 / planner 20 / tester 20 / reviewer 12 in `standard`) |
| `FACTORY_TIMEOUT_SECONDS` | _(leer)_ | Prozess-Timeout pro Stufe (`--timeout`); ohne Wert Faktor der Aufwand-Klasse (0,5×/1×/1,5× von 600 s); Kill der Prozessgruppe |
| `FACTORY_RUN_LAUNCHER` | `subprocess` | `queue`: UI publiziert nur, ein separater Worker (`mise run worker`) führt aus. Von `mise run ui:queue` gesetzt |
| `FACTORY_MAX_REPAIRS` | _(leer)_ | Gemeinsame Zusatzversuche für Gate und Review (`--max-repairs`); ohne Wert aus der Aufwand-Klasse (1/2/3) |
| `FACTORY_WORKTREE_ROOT` | `.factory-worktrees/` | Ablage der Worktrees (`--worktree-root`) |
| `FACTORY_SANDBOX` | `process` | `docker` nur für den eingefrorenen Testbefehl (Docker nötig). |
| `FACTORY_SANDBOX_IMAGE` | `python:3.11-slim` | Image für den Test-Container. |
| `FACTORY_REVIEW_MODE` / `--review-mode` | `strict` | `demo` ist kein Offline-Modus. Für modellfreie Tests [Fake-Agenten](#3-testlauf-ohne-ki) verwenden. |
| `FACTORY_TICKET_ROOTS` | `{worktree_root}` + `FACTORY_ROOT/examples` | Zusätzliche erlaubte Wurzeln für Ticket-Sidecars (pfadgetrennte Liste). |
| `FACTORY_ALLOWED_HOSTS` | `127.0.0.1`, `localhost`, `[::1]`, `testserver` | Erlaubte `Host`-Header der Monitor-UI (TrustedHost, DNS-Rebinding). `testserver` ist der TestClient-Host von FastAPI für Tests. |
| `MONITOR_PORT` | `8765` | Port der Monitor-UI; der Bind bleibt immer `127.0.0.1` |
| `FACTORY_UI_REPOS` | leer | Zusätzliche erlaubte Repos für die Monitor-UI (Liste, `os.pathsep`-getrennt) |
| `FACTORY_NOTIFY_WEBHOOK` / `--webhook` | leer | POSTet jede Gate-/Review-/Human-Notification als JSON an diese URL. |
| `FACTORY_NOTIFY_BASE_URL` / `--base-url` | `http://127.0.0.1:8765` | Basis-URL für Task-Links in Notifications; leer schaltet Links ab. |
| `--no-desktop` | aus | Unterdrückt `osascript`/`notify-send`; Log und Webhook bleiben. |
| Worker `--once` / `--durable` / `--nats-url` / `--log-level` | aus / `orchestrator-worker` / `NATS_URL` / `INFO` | Einmaliger Durchlauf, Consumer-Name, NATS-URL und Log-Stufe des Queue-Workers (`orchestrator/worker.py`). |
| Notify `--once` / `--durable` / `--nats-url` | aus / `factory-notifier` / `NATS_URL` | Einmaliger Durchlauf, Consumer-Name und NATS-URL des Notifiers (`monitor/notifications.py`). |
| Apply `--receipt` / `--task-id` | eine Angabe | Kopieren erfordert außerdem `--worktree` und `--repo`. |
| Apply `--recover` | aus | Task-ID angeben, Ziel mit `--repo` wählen. [Wiederherstellung](docs/OPERATIONS.md#abgebrochenes-apply) |
| Apply `--dry-run` | aus | Prüft und druckt, schreibt nicht. |

</details>

## Grenzen & Hinweise

- Agenten laufen als Host-Prozesse; `FACTORY_SANDBOX=docker` isoliert nur den Testbefehl — keine OS-Sandbox für Agenten oder deren Bash.
- JetStream ist hier ein lokales Best-Effort-Log (Limits-Retention), kein signiertes Audit-Log: keine NATS-Auth, keine Signaturen, kein WORM-Archiv. Ein lokaler Client kann jedes Subject publizieren.
- Prompt-Injection bleibt möglich: Der Review-Hash bindet das Urteil an den geprüften Stand, nicht an die Ehrlichkeit des Modells.
- Apply ist eine Kopie (kein git merge) und nicht über viele Dateien crash-atomar; ein Absturz hinterlässt ein Journal, das per `--recover` zurückrollt. Einen automatischen git commit gibt es nicht — das Ziel bleibt uncommitted.
- Bestehende Streams werden beim Start nicht verändert. `nats:limits` ändert nur die drei Aufbewahrungsgrenzen, nicht das Duplikatfenster. `nats:reset` ist keine Migration.
- Die Live-Pipeline ohne API-Key endet in `strict` (Default) mit Exit `1`; Standalone-Apply braucht `--task-id` oder `--receipt`. Details: [Flags](#flags) und [Ergebnis übernehmen](#ergebnis-übernehmen).
- Die Event-Typen sind die geschlossene Menge in `events/schema.py`; neue Events erscheinen unter `factory.<taskId>.<typ-ohne-factory-Präfix>` (Details: [Isolation im Detail](#isolation-im-detail)).

Nicht in diesem Baum (Erweiterungen): containerisierte Agenten, NATS-Auth, signierte Hash-Ketten, WORM-Archiv, `duplicate_window` auf einem bestehenden Stream, OS-Bash-Confinement (Landlock, Seatbelt, gVisor).

## Tests

Die [Live-LLM-Suite](docs/LIVE-TESTS.md) verwendet die eigenen Qualitätsaufgaben. `mise run bench:live:smoke` zeigt nur die fünf geplanten Starts; echte Modellaufrufe benötigen eine separate Kostenfreigabe und isolierte Container.

Die [unabhängige Qualitätsprüfung](docs/QUALITY.md) enthält zehn Pilotaufgaben und einen vollständigen Katalog mit 30 Aufgaben. `mise exec -- python -m scripts.quality controls` prüft die Auswertung offline mit bekannten Lösungen.

Die schnelle Suite benötigt kein NATS. Die Integrationssuite startet einen eigenen JetStream-Testserver.

<details>
<summary><b>Testbefehle, Coverage-Floor und NATS-Backend im Detail anzeigen</b></summary>

```bash
mise run lint              # Ruff
mise run test              # schnelle Tests ohne NATS
mise run test:changed      # nur Fast-Tests, die von geänderten Dateien betroffen sind
mise run test:all          # inklusive Integrationsfälle
mise run test:integration  # nur Tests mit echtem NATS
mise run coverage          # Fast-Suite mit Coverage, Floor 85 %
mise run typecheck         # mypy über agents, events, orchestrator, monitor
```

Die CI prüft außerdem alle Python-Module inklusive Unterverzeichnissen auf
maximal 900 Zeilen pro Datei und 180 Zeilen pro Funktion. Die modulspezifischen
Coverage-Grenzen stehen in `scripts/check_ratchets.py`. Fehlende Module im
Bericht gelten als Fehler. Lokal dieselben Prüfungen ausführen:

```bash
mise exec -- python -m pytest tests/ -q -m "not integration" --cov --cov-report=json:coverage.json
mise exec -- python scripts/check_ratchets.py --coverage coverage.json
```

Direkt mit pytest:

```bash
python -m pytest tests/ -q -m "not integration"
python -m pytest tests/ -q
python -m pytest tests/ -q -m integration
python -m pytest tests/ -q --lf   # nach einem roten Lauf: nur die Fehlschläge
python scripts/test_changed.py --list   # betroffene Fast-Tests nur anzeigen
```

Die schnelle Suite muss mindestens **85 %** Line-Coverage über `agents`, `events`, `orchestrator` und `monitor` halten; `mise run coverage` bricht darunter ab. `mise run typecheck` prüft dieselben Pakete mit mypy (Python 3.11).

Für lokale Änderungen wählt `mise run test:changed` nur die betroffenen Fast-Tests: geänderte Quelldateien werden über den statischen Importgraphen auf direkte und transitive Testimporte abgebildet; Templates/Static wählen Monitor-Tests, Doku-Änderungen die Doku-/README-Tests, geteilte Fixtures/Konfiguration oder unbekannte Pfade fallen sicher auf die volle Fast-Suite zurück. Mit `mise run test:changed -- --list` nur anzeigen, mit `--base origin/main` gegen einen anderen Stand vergleichen; zusätzliche pytest-Argumente stehen nach `--`. Vor dem Abschluss bleibt `mise run test` die verpflichtende volle Fast-Suite.

Tests, die die Fixture `nats_url` anfordern, werden automatisch mit `integration` markiert. Der schnelle Lauf braucht weder NATS noch Docker; der volle Lauf startet **einen** NATS für die gesamte Session auf einem freien Port. Ein laufender NATS auf 4222 ist dafür nicht nötig, und der Dev-Container aus `mise run nats` bleibt unberührt. Liegt `nats-server` im PATH, nutzt die Suite den Host-Prozess. Sonst startet sie `nats:2.11-alpine` in einem temporären Container — beim ersten Docker-Lauf wird das Image einmalig geladen — und leert den Stream `FACTORY` vor jedem Test.

Das Backend erzwingst du mit `NATS_TEST_BACKEND=native` oder `NATS_TEST_BACKEND=docker`; ein anderes Image setzt `NATS_TEST_IMAGE`. Unter PowerShell lautet die Zeile `$env:NATS_TEST_BACKEND="docker"; mise run test:integration`.

</details>

## Plattformen

<details>
<summary><b>Plattform-Übersicht anzeigen</b></summary>

| Host | Empfohlen |
| --- | --- |
| Linux | Docker Engine mit Compose-Plugin (oder `nats-server`) |
| macOS | Docker Desktop, Colima oder `nats-server` |
| Windows | Docker Desktop mit WSL2-Backend, mise und git nativ; alternativ WSL2 |

Ubuntu prüft bei Pull Requests und Pushes auf `main` Lint, Typen, schnelle Tests und Live-NATS-Integration. Die schnellen Tests für macOS und Windows laufen separat nachts oder manuell. Der native Windows-Job ist nicht blockierend; Pause/Resume ist dort ohne `SIGSTOP`/`SIGCONT` nicht verfügbar. Für die vollständige Prozesssteuerung unter Windows WSL2 verwenden.

`mise run doctor` prüft Python, git und das NATS-Backend und nennt den passenden Startbefehl.

</details>

## mise-Tasks

<details>
<summary><b>Alle `mise run`-Tasks anzeigen</b></summary>

Die Tasks sind in `mise.toml` definiert. Prozesssteuerung wie Pause/Resume benötigt POSIX-Signale.

| Task | Was er tut |
| --- | --- |
| `install` (Alias `i`) | Python-Abhängigkeiten in die venv installieren |
| `doctor` | Python, git, Docker/Compose und das NATS-Backend prüfen |
| `nats` | NATS mit JetStream als Docker-Container starten, bis der Healthcheck grün ist |
| `nats:limits` | Stream-Limits vergleichen; [Migration](docs/OPERATIONS.md#konfiguration-und-migration) nur mit `-- --execute` |
| `bench:stream` | Isolierter [Lasttest](docs/OPERATIONS.md#reproduzierbarer-lasttest) bis eine Million Nachrichten, separat von `test:all` |
| `nats:status` | Container-Status und Health anzeigen |
| `nats:logs` | Den Container-Logs folgen |
| `nats:down` | Container stoppen, JetStream-Volume behalten |
| `nats:reset` | Container stoppen und JetStream-Volume löschen |
| `nats:native` | Host-`nats-server` als Fallback ohne Docker |
| `test` | Schnelle Suite ohne NATS (`pytest -m "not integration"`, ~17 s) |
| `test:changed` | Nur betroffene Fast-Tests (Importgraph; `-- --list`, `--base REF`) |
| `test:all` | Volle Suite inkl. NATS-Integration (`pytest tests/ -q`, ~5 min) |
| `test:integration` | Nur die NATS-Integrationsfälle |
| `lint` | `ruff check .` |
| `typecheck` | `mypy` über `agents`, `events`, `orchestrator`, `monitor` |
| `coverage` | Fast-Suite mit Coverage und 85-%-Floor |
| `run` | Sample-Ticket mit den konfigurierten Live-Agenten ausführen |
| `monitor` | Event-Kette in der Konsole, z. B. `mise run monitor -- --task-id <id>` |
| `ui` | Monitor-UI auf `127.0.0.1:8765` starten |
| `ui:queue` | Monitor-UI im Queue-Modus (publiziert nur Commands) |
| `worker` | Durabler Consumer für `factory.command.requested` |
| `cleanup` | Alte abgeschlossene Läufe auflisten; erst mit `--execute` entfernen. [Aufbewahrung](docs/OPERATIONS.md) |
| `notify` | Durabler Consumer für Gate-/Review-/Human-Benachrichtigungen |

</details>

[Dokumentationsverzeichnis](docs/README.md) · [Historische Entwürfe und Pläne](docs/superpowers/README.md)

## Projektstruktur

<details>
<summary><b>Dateibaum des Repos anzeigen</b></summary>

```text
.
├── LICENSE                   # MIT
├── README.md                 # dieses Dokument: 101, Schnellstart, Referenz
├── pyproject.toml            # Tool-Konfiguration (ruff, mypy, Coverage)
├── pytest.ini                # Test-Marker und Suite-Optionen
├── docs/
│   ├── natsforge-og.jpg      # GitHub-Banner (2560×1280)
│   ├── README.md             # Wegweiser und Druckhinweise
│   ├── video/                # Einführungsfilm, PDF-Folien und Sprechertext
│   ├── MONITOR.md            # UI und Events
│   ├── OPERATIONS.md         # JetStream, Recovery, Cleanup
│   ├── TARGET-CONTRACT.md    # Zielprojekt konfigurieren
│   ├── THREAT-MODEL.md       # Trust boundaries und bekannte Grenzen
│   ├── diagram-pipeline.svg
│   ├── diagram-isolation.svg
│   ├── diagram-events.svg
│   ├── cheatsheet.pdf        # UI + mise, A4 zum Ausdrucken
│   ├── cheatsheet.html
│   ├── cheatsheet-verwendung.pdf  # Projekt-Nutzung kompakt erklärt
│   ├── cheatsheet-verwendung.html
│   └── superpowers/          # specs/ (Design-Lock) und plans/
├── .github/workflows/ci.yml  # ruff, mypy, Coverage-Floor, pytest (ubuntu, push); macos.yml # macOS fast tests (nightly)
├── mise.toml                 # Python 3.11, venv, Tasks
├── compose.yaml              # NATS JetStream als Docker-Container
├── scripts/
│   ├── stream_limits.py      # explizite Migration der Aufbewahrungsgrenzen
│   ├── check_ratchets.py     # Größen- und Coverage-Grenzen
│   ├── test_changed.py       # importgraphbasierte Testauswahl für lokale Änderungen
│   └── doctor.py             # Host-Voraussetzungen prüfen
├── requirements.txt
├── .env.example
├── orchestrator/
│   ├── main.py               # CLI, Stufen, Repair, Gate-Exit
│   ├── pipeline.py           # Ablaufsteuerung, Checkpoint/Resume
│   ├── stages_*.py           # Triage, Plan/Test, Build/Gate, Review/Apply
│   ├── cleanup.py            # Aufbewahrung und Bereinigung alter Läufe
│   ├── policy.py             # Task-ID-, Limit-, Repo- und Pfadprüfung
│   ├── target_contract.py    # factory.toml: Testbefehl + write_roots
│   ├── stream_config.py      # Aufbewahrung und Migration
│   ├── stream_reader.py      # Replay bis zum Snapshot-Stand
│   ├── evidence.py           # erkannte Lücken in der Historie
│   ├── run_spec.py           # gemeinsamer Startvertrag
│   ├── nats_client.py        # Stream, Publish-Retry, Replay
│   ├── changeset.py          # kanonische Pfade + sha256
│   ├── sandbox.py            # Prozess-Policy, optionaler Test-Container
│   ├── apply.py              # Receipt-gebundenes Kopieren nach --repo
│   ├── outputs.py            # volle Stufen-Ausgabe als gehashtes Sidecar-Artefakt
│   ├── worker.py             # durabler Command-Consumer (Queue-Modus)
│   ├── run_register.py       # gemeinsames Run-Register (Betriebszustand)
│   └── worktree.py           # isolierte git worktrees + _meta
├── agents/
│   ├── harness.py            # gemeinsame Hooks, Guards, Event-Payloads, Fencing
│   ├── plan_schema.py        # Pflicht-Abschnitte des Planner-Plans (Gate für Planner + Orchestrator)
│   ├── triage.py             # Klassifikation vor der Workflow-Auswahl
│   ├── planner.py            # Plan-Sidecar (5 Pflicht-Abschnitte), kein Code, kein Web
│   ├── tester.py             # Tests zuerst, Writes nur write_roots
│   ├── builder.py            # Code, --plan Pflicht, kein Web
│   ├── verifier.py           # Gate: Testbefehl + Diff + Events
│   ├── reviewer.py           # Qualität: passed / rejected / needs_human, fail-closed
│   └── researcher.py         # optional, einziges Web
├── events/schema.py          # Event-Vertrag
├── monitor/
│   ├── cli.py                # replay + --live
│   ├── app.py                # HTMX UI (mise run ui)
│   ├── serve.py              # plattformneutraler UI-Start
│   ├── cache.py              # Eventdaten und Zusammenfassungen
│   ├── metrics.py            # System health
│   ├── routes/               # HTTP- und SSE-Endpunkte
│   ├── index.py              # Stream-Projektion
│   ├── flow.py                # Stufen-Historie (Order, Work, Artifacts, Result)
│   ├── render.py              # HTML-Rendering der Ansichten
│   ├── files.py               # Diff-Ansicht, Worktree-Pfadprüfung, Output-Artefakte
│   ├── runs.py               # RunManager, Steuerung, Subprozess/Queue
│   ├── run_*.py              # Prozessstart, Handles und Register
│   ├── repositories.py       # Zielauswahl und Testhinweise
│   ├── scaffolding.py        # Projektvorlagen für New project
│   ├── projection.py         # Rollen und Urteile für Status und Flow
│   ├── status.py             # Stage/Gate/Review/Human aus Events
│   ├── dashboard.py          # Filter, Status-Zählung, Fehlergruppen
│   ├── human.py              # Human-Request/-Decision lesen und binden
│   ├── notifications.py      # Durable Gate-/Review-Notifications
│   ├── sidecars.py           # Ticket/Plan/Research, sandboxed
│   ├── static/               # CSS/JS der UI
│   └── templates/            # Jinja2-Templates (HTMX-Seiten)
├── tests/bench_stream.py     # separate JetStream-Lastmatrix
├── tests/fakes/              # Fake-Agenten für den Demo-Lauf
├── examples/               # versionierte Tickets
│   ├── go-invaders.md
│   ├── go-invaders-v2.md
│   ├── pomodoro-timer.md
│   ├── sample_ticket.md
│   └── web-app.md
└── targets/                # lokale Arbeitskopien (gitignored, nur .gitkeep + README.md)
```

</details>

## License

MIT. Siehe [LICENSE](LICENSE).
