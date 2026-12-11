# MVP-Plan: Umsetzung der Punkte 4–8 (Apply-Atomarität, Monolithen, Coverage, Entrypoint-Duplikation, Betrieb)

> **Status:** Umgesetzt am 2026-12-11 (Fast-Suite, Lint, mypy grün; Integrationslauf separat). Abweichungen: `_build_gate` wurde als Ganzes verschoben statt in `_build_once`+Loop geteilt; `build_flow`-Dispatch in `flow_build.build()` noch nicht weiter zerlegt (Ratchet-Baseline); C901-Ratchet steht bei 20 mit Baseline-`noqa`s statt 10; Pipeline-Stage-Coverage-Floors sind Fast-Suite-Floors (Stage-Körper laufen gegen live NATS in `test:all`); die Monitor-Anzeige offener Journals (4B) ist die CLI-Ausgabe von `--recover` plus `incomplete_apply_tasks()`-Helfer, keine UI-Anzeige.
> **Bezug:** Kritische Bewertung vom 2026-12-11, Prioritäten 4–8. Die Punkte 1–3
> (Evidence-Authentizität, Agenten-Sandbox, Retention) sind für das MVP
> **bewusst deferred** und nicht Teil dieses Plans (siehe `docs/THREAT-MODEL.md`).
> Sie werden erst mit einem Zielwechsel (Mehrbenutzer, fremde Tickets, Audit-Anspruch) wieder relevant.

**Ziel:** Die Fabrik bleibt als lokaler Einplatz-MVP in der Entwicklungsgeschwindigkeit tragfähig:
ein crash-sicherer Apply, zerlegte Monolithen, ehrliche Coverage auf dem Kern, genau eine
Quelle für Lauf-Kommandos und ein Mindestmaß an Betriebs-Hygiene (Logging, Cleanup, Plattform-Wahrheit).

**Nicht-Ziele:** keine neuen Features (keine neuen Strategien, Rollen, Event-Typen, UI-Funktionen),
keine Änderung an Event-Schema/Subjects, keine Änderung am CLI-Flag-Umfang, keine OS-Sandbox,
keine NATS-Auth, kein WAL-/Commit-Mechanismus im Factory-Code (die Factory committet nie).

**Tech Stack:** Python 3.11, pytest (Fast-Suite ohne NATS + `test:all` mit Integration),
ruff, mypy, coverage mit 70-%-Floor. Eingefrorene Testverträge aus
`docs/superpowers/plans/2026-12-05-target-test-contract.md` bleiben unangetastet.

## Global Constraints

- Test first: pro Aufgabe zuerst ein fehlschlagender Test, dann Code. Refactor-Phasen (2, 3) sind
  verhaltensneutral: bestehende Suite muss ohne Teständerungen grün bleiben, außer explizit
  benannte Golden-Tests (argv-/Payload-Snapshots).
- Vor jeder als „fertig“ gemeldeten Phase: `mise run lint && mise run typecheck && mise run test`;
  nach Phase 3 und 4 zusätzlich `mise run test:all` (Integration gegen live NATS).
- Keine Commits/Push/Merges und kein Start der Host-UI ohne explizites Operator-GO.
- Working Tree ist aktuell mit fremden Änderungen (Go-Beispiel-Umbau) belegt: Jede Phase arbeitet
  auf eigenen Dateien (File Map unten) und fasst die fremden Änderungen nicht an.
- Monitor-UI-Regel bleibt: Polling-Partials mit `hx-swap="outerHTML"` haben genau ein Wurzelelement.
  Beim Router-Split (Phase 3B) dürfen sich die gerenderten Wurzeln nicht ändern.
- Resume-Kompatibilität: `_meta/<taskId>/state.json` (PipelineState-Serialisierung) bleibt
  bytekompatibel lesbar; alte Checkpoints müssen nach dem Split weiterladen (Test in Phase 3A).

## Ausgangslage (gemessen 2026-12-11, frische venv, Python 3.12)

| Befund | Messwert | Ort |
|---|---|---|
| Apply nicht atomar: Deletes per `unlink`, dann `unlink`+`os.replace` je Datei; Crash dazwischen = Teilbaum; Original vor `os.replace` schon gelöscht | Loop in `apply_changes` | `orchestrator/apply.py:213–276` |
| `Pipeline` ist eine ~1.400-Zeilen-Klasse in einer 1.928-Zeilen-Datei; `__init__` allein 132 Zeilen mit 25 Parametern; `_build_gate` 183 Zeilen | `class Pipeline` ab Z. 497 | `orchestrator/pipeline.py` |
| `create_app` ist eine einzige 986-Zeilen-Funktion (Helpers + 17 Routen als Closures) | `create_app` ab Z. 157 | `monitor/app.py` |
| `build_flow` 558 Zeilen, `render_event` 268 Zeilen | | `monitor/flow.py:342`, `monitor/render.py:142` |
| Drei Entrypoints bauen Lauf-argv/Payloads parallel: CLI-Parser (`main.py`), `parse_command`+`command_argv` (Worker), `_run_form`-Validierung + handgebautes `cmd` (`runs.py`) | | `orchestrator/main.py:36ff`, `orchestrator/worker.py:101ff,215ff`, `monitor/runs.py:678ff,821ff` |
| Coverage gesamt 73,9 %, aber Kern dünn: `pipeline.py` 39 %, `worker.py` 43 %, `nats_client.py` 42 %, `agents/planner.py` 31 %, `agents/triage.py` **0 %** (LLM-Pfad `run_triage`), `agents/reviewer.py` 50 % | Fast-Suite, 729 bestanden / 2 umgebungsbedingt fehlgeschlagen | `pyproject.toml` [tool.coverage] |
| 47 `print(` außerhalb von CLI-Präsentation/Dry-Run; `logging` nur in `worker.py`, `nats_client.py`, `notifications.py` | | v.a. `orchestrator/main.py` (20), `pipeline.py` (5), `apply.py` (5) |
| Kein Cleanup-Job: Worktree-Entfernung nur opt-in (`--cleanup`) oder per Monitor-Delete; `_runs/`, `_tickets/`, `_meta/` wachsen unbegrenzt | | `orchestrator/worktree.py:98ff`, `monitor/runs.py:684ff` |
| Plattform-Behauptung „Linux, macOS und Windows“ ohne Windows-CI (Push-CI nur Ubuntu, macOS nur nightly/nicht-blockierend); Pause/Resume nutzt `SIGSTOP`/`SIGCONT`/`killpg` | | `.github/workflows/ci.yml`, `monitor/runs.py:516ff`, `orchestrator/sandbox.py:133` |

## Reihenfolge und Abhängigkeiten

```
Phase 0  Scope-Freeze + Baseline-Ratchets          (1 PT)      ─┐
Phase 1  Coverage auf dem Kern (Punkt 6)           (3–4 PT)    ─┤ muss vor Refactors stehen
Phase 2  Ein RunSpec für alle Entrypoints (Punkt 7)(2–3 PT)    ─┤ ändert Pipeline-Signatur → vor Phase 3A
Phase 3  Monolithen zerlegen (Punkt 5)             (8–10 PT)   ─┤ 3A Pipeline, 3B Monitor, 3C Flow/Render
Phase 4  Apply-Journal + Recovery (Punkt 4)        (3 PT)      ─┤ unabhängig, kann parallel zu 3B laufen
Phase 5  Betrieb: Logging, Cleanup, Plattform (Punkt 8)(3–4 PT)┤ 5C braucht Entscheidung Windows-CI ja/nein
Phase 6  Scope-Freeze dauerhaft verankern (Punkt 7 Rest) (0,5 PT)
```

Gesamt: **~20–25 Personentage** (eine entwickelnde Person). MVP-taugliche Zwischenschnitte:
nach Phase 1–2 ist die Fabrik bereits sicher weiterentwickelbar (Release A); Phase 4 ist der
einzige Punkt mit echtem Nutzer-Risiko und sollte vor dem ersten „echten“ Apply auf ein
fremdes Repo gezogen werden.

---

## Phase 0: Scope-Freeze und Baseline-Ratchets (Punkte 7, 8) — 1 PT

**Dateien:** `AGENTS.md`, `pyproject.toml`, `.github/workflows/ci.yml`, neu `scripts/check_ratchets.py`

- [ ] Feature-Freeze in `AGENTS.md` vermerken: bis zum Abschluss von Phase 4 keine neuen
      Strategien, Agenten-Rollen, Event-Typen oder UI-Features; nur Bugfixes und dieser Plan.
- [ ] Baseline-Messung einfrieren: `scripts/check_ratchets.py` meldet (a) Zeilen je Datei für die
      vier Monolithen, (b) längste Funktion je Modul, (c) Coverage je Modul aus `coverage.json`.
      Ausgabe ist informativ; die **Schwellen** stehen in der Datei und dürfen nur sinken
      (Datei-Limits) bzw. steigen (Coverage-Floors) — „Ratchet“ gegen Rückfälle.
- [ ] Ruff-Komplexität aktivieren, zunächst nur messend: `C901` mit `max-complexity = 15`
      und Baseline-Ausnahmen als Liste in `pyproject.toml` (jede Ausnahme mit Phasen-Verweis).

**Abnahme:** `check_ratchets.py` läuft in der venv ohne NATS; CI soll es erst ab Phase 3 blockierend fahren.

## Phase 1: Coverage auf dem Kern heben (Punkt 6) — 3–4 PT

Muss **vor** den Refactors stehen: Die neuen Tests sind das Sicherheitsnetz für Phase 2/3.
Alle neuen Tests NATS-frei (Fakes in `tests/fakes/`, `create_app(index=...)`-Injektion),
wie in `AGENTS.md` gefordert.

### 1A. LLM-Agenten-Pfade mit Fake-SDK abdecken — `agents/triage.py` 0 % → ≥ 75 %

- [ ] Bestehende Muster aus `tests/test_prompt_harness.py` / `tests/fakes/fake_triage.py` wiederverwenden:
      Fake-Ersetzungen für den Agent-SDK-Aufruf, damit `run_triage` ohne Modell/Key läuft.
- [ ] Fälle: gültige Classification-Antwort wird geparst und publiziert; fehlende/invalide JSON-Antwort
      → fail-closed wie beim Reviewer (`unavailable`-Semantik bzw. deterministischer Fallback laut Spec);
      Repo ohne Vertrag/Stack-Marker → Reject-Pfad (deterministischer Teil ist schon in
      `tests/test_triage.py` abgedeckt — nicht doppeln, nur den LLM-`run_*`-Pfad ergänzen).
- [ ] Analog `agents/planner.py` 31 % → ≥ 60 % und `agents/reviewer.py` 50 % → ≥ 70 %:
      nur die Entry-Point-einmaligen Fälle hier; Policy-Matrix bleibt kanonisch in
      `tests/test_harness.py` (keine Guard-Duplikate).

### 1B. Pipeline- und Worker-Entscheidungslogik — `pipeline.py` 39 % → ≥ 60 %, `worker.py` 43 % → ≥ 65 %

- [ ] Reine Helfer direkt testen (kein NATS): `_latest_gate/_latest_review/_latest_review_hash`
      (`pipeline.py:424ff`), `gate_approved_hash`, Budget-Ableitungen `_budgets/_role_turns/_stage_timeout`.
- [ ] Stage-Ablauf mit den vorhandenen Fakes aus `tests/test_pipeline_resume.py` und
      `tests/test_orchestrator.py` erweitern: Repair-Schleife (max_repairs), `needs_human`-Versiegelung,
      Triage-Terminal (`reject`/`needs_human` ohne Builder), Resume nach Stage-Grenze.
- [ ] Worker: `parse_command` als reine Funktion tabellengetrieben testen (alle Felder, Legacy-`researcher: true`,
      ungültige Limits, Repo außerhalb der Allowlist, Ticket außerhalb `_tickets`) —
      die Mehrzahl der `worker.py`-Zeilen ist bereits pur; der `handle`-Loop bleibt Integrationstest (`test:all`).

### 1C. `nats_client.py` 42 % → ≥ 60 % (nur Fast-Pfad)

- [ ] Stream-Konfigurationsprüfung (`_stream_mismatches`, `ensure_stream`) mit Fake-JetStream-Objekt
      aus `tests/fakes/`; Scoped-Subject-Bildung ist schon über `events/schema.py` (91 %) abgedeckt — nicht doppeln.

### 1D. Per-Modul-Floors statt nur Gesamt-Floor

- [ ] `scripts/check_ratchets.py` (Phase 0) um Coverage-je-Modul erweitern; CI-Job fährt
      `--cov-report=json` und prüft die Floors aus 1A–1C. Gesamt-Floor 70 % bleibt.
- [ ] Floors als Ratchet: Werte von Phase 1 sind Minimum, werden in Phase 3 nach dem Split auf
      die neuen Modulnamen übertragen.

**Abnahme:** Fast-Suite grün; `triage.py` ≥ 75 %, `pipeline.py` ≥ 60 %, `worker.py` ≥ 65 %;
kein Modul der vier Monolithen unter seinem Floor.

## Phase 2: Ein `RunSpec` für alle Entrypoints (Punkt 7) — 2–3 PT

Heute definieren drei Stellen, was ein „Lauf“ ist, und zwei davon bauen argv-Listen von Hand.
Ziel: **eine** Dataclass, **ein** `to_argv()`, **ein** Validierungsort (`orchestrator/policy.py`-Helfer
wie `_bounded_int` sind bereits zentral — hier werden sie die einzige Quelle).

### 2A. `orchestrator/run_spec.py` neu

- [ ] `RunSpec` (frozen dataclass): `ticket, repo, task_id, worktree_root, nats_url, max_turns,
      timeout, max_repairs, review_mode, strategy, research_mode, researcher_module, repair_reason,
      repair_of, apply, cleanup, agent_modules` (planner/tester/builder/verifier/reviewer/triage).
- [ ] `RunSpec.to_argv() -> list[str]` ist der **einzige** argv-Bauer. Regeln aus den heutigen
      drei Stellen zusammenführen und als Golden-Tests festschreiben, u. a.: Budgets `None` →
      Flag fehlt komplett (Auto-Semantik der Pipeline); `strategy == "auto"` → kein Flag;
      Legacy-`researcher=true` im Worker-Payload → `--researcher` mit Default-Modul;
      `research_mode`-Ableitung (`on` wenn Researcher gesetzt).
- [ ] `RunSpec.from_cli_args(namespace)` in `main.py` ersetzt die 25-Parameter-Kette in
      `run_pipeline()`; `Pipeline.__init__` nimmt ab Phase 3A `RunSpec` entgegen.

### 2B. Die drei Entrypoints auf `RunSpec` umstellen (Adapter bleiben dünn)

- [ ] `monitor/runs.py`: `_run_form` validiert nur noch in einen `RunSpec` (UI-Fehlermeldungen
      bleiben deutsch/englisch wie heute je nach Schicht); das handgebaute `cmd` (Z. 821ff) wird durch
      `spec.to_argv()` ersetzt. Der Queue-Pfad schreibt denselben `RunSpec` in den
      `factory.command.requested`-Payload (Felder unverändert — kein Schema-Bruch).
- [ ] `orchestrator/worker.py`: `parse_command` gibt einen `RunSpec` zurück (`CommandSpec` wird
      darin aufgehen oder als Alias bleiben); `command_argv()` delegiert an `spec.to_argv()`
      und bleibt als Kompatibilitäts-Shim eine Phase lang bestehen, mit Deprecation-Kommentar.
- [ ] `orchestrator/main.py`: `parse_args` unverändert (Operator-Fläche bleibt); daraus wird ein
      `RunSpec` gebaut. `--apply`/`--cleanup` sind Teil des Spec, nicht Seiteneffekte im Monitor.

**Abnahme:** `tests/test_worker.py`, `tests/test_monitor_runs.py`, `tests/test_orchestrator.py` grün
ohne Anpassungen außer den neuen Golden-Tests in `tests/test_run_spec.py`; `grep` findet genau
**eine** argv-Konstruktion für Läufe (`run_spec.py`).

## Phase 3: Monolithen zerlegen (Punkt 5) — 8–10 PT

Reines Refactor: keine Verhaltens-, Event- oder HTML-Änderung. Reihenfolge 3A → 3B → 3C,
jede Teilaufgabe ein eigener, grün zu haltender Schnitt.

### 3A. `orchestrator/pipeline.py` (1.928 Z.) → Facade + Stage-Module (< 600 Z. Facade)

Extraktionsreihenfolge (kleinste Schnitte zuerst, je Schritt Suite grün):

- [ ] `pipeline_events.py`: die reinen Event-Helfer (`_latest_gate`, `_latest_review*`,
      `_has_type`, `gate_approved_hash`, `_review_event_id`).
- [ ] `pipeline_state.py`: `PipelineState` inkl. `from_dict`/`load`/`save` und
      `ensure_checkpoint_matches`/`ensure_strategy_matches` — Serialisierung bleibt kompatibel
      (Resume-Test mit altem Fixture-JSON aus Phase 1B).
- [ ] `pipeline_setup.py`: Worktree öffnen/resumieren/erstellen (`_open_worktree`,
      `_resume_worktree`, `_create_worktree`), `_publish_task_created`, `_prepare_env`, `_echo`.
- [ ] Stage-Module mit gemeinsamem Kontext-Objekt statt 25 `self.*`-Zugriffen:
      `stages_triage.py` (`_triage_stage`, `_apply_classification`, `_publish_triage_*`),
      `stages_plan.py` (`_research`, `_plan`, `_confirm_strategy`, `_collect_output_artifacts`),
      `stages_build.py` (`_test`, `_build_gate` — die 183-Zeilen-Schleife wird in
      `_build_once` + Repair-Loop geteilt), `stages_review.py` (`_review`, `_seal_apply`, `_apply_sealed`).
      Jedes Stage-Modul bekommt den `PipelineContext` (js, state, paths, spec, budgets) explizit.
- [ ] `Pipeline.__init__` schrumpft auf `RunSpec`-Annahme + Triage-Vorentscheidung
      (die gehört fachlich in `stages_triage`/`classification.py`, nicht in den Konstruktor);
      `execute()`/`_run_stages` bleiben die dünne Ablaufsteuerung. `main.run_pipeline(spec)`
      ist dann ein Einzeiler.

**Abnahme:** `pipeline.py` ≤ 600 Zeilen, keine Methode > 150 Zeilen, `test_pipeline_resume.py`
+ `test_orchestrator.py` + `test:all` grün, Floors aus 1D auf neue Module übertragen.

### 3B. `monitor/app.py`: `create_app` (986-Zeilen-Funktion) → Router-Module (< 200 Z. Wiring)

- [ ] Shared-Kontext (`index`, `runs`, Tokens, Publisher) in eine `AppDeps`-Dataclass
      (`monitor/deps.py`); Helfer `_ctx`, `_examples`, `_can_delete`, `_flow`, `_sidecars`
      wandern dorthin bzw. in die jeweiligen Router.
- [ ] Vier `APIRouter`: `routes/tasks.py` (home, create, partial, page, flow, summary, sources,
      events, console), `routes/control.py` (cancel/pause/resume/repair/delete),
      `routes/decision.py` (`task_decision` + `_human_view`), `routes/apply.py`
      (changes, apply, dry-run, live-SSE).
- [ ] `create_app(index=...)`-Signatur und Test-Injektion bleiben unverändert;
      gerenderte HTML-Wurzeln der Partials bleiben identisch (HTMX-`outerHTML`-Regel).

**Abnahme:** `app.py` ≤ 300 Zeilen (Wiring + Middleware), alle Monitor-Tests grün ohne
Route-/HTML-Änderungen.

### 3C. `monitor/flow.py` + `monitor/render.py` entzerren

- [ ] `build_flow` (558 Z.): die Event-Iteration wird zu `flow_collect.py` (Rollen-Gruppierung,
      `StageRun`-Aufbau), die Finalisierung (`Outcome`, Completion-Detail) zu `flow_outcome.py`;
      `build_flow` orchestriert nur noch (< 150 Z.).
- [ ] `render_event` (268 Z.): Aufteilung nach Event-Familie in `render_lines` —
      Triage-Zeilen (`_triage_*`), Verdict-Zeilen (`_verdict_line` u. a.), Tool-/Dateizeilen;
      `render.py` exportiert weiter dieselben Namen.
- [ ] Ruff-Ratchet aus Phase 0 auf `C901 max-complexity = 10` senken, sobald 3A–3C durch sind.

**Abnahme:** keine Datei > 900 Zeilen, keine Funktion > 180 Zeilen im Monitor;
`test_monitor_*` grün.

## Phase 4: Apply crash-sicher machen (Punkt 4) — 3 PT

Datei: `orchestrator/apply.py` (`apply_changes`, Z. 213–276), Tests: `tests/test_apply.py`.

**Ehrliches Ziel:** Multi-Datei-Apply kann auf einem POSIX-Dateisystem nicht atomar sein.
Erreichbar und fürs MVP ausreichend ist **crash-erkennbar + rollback-fähig + idempotent wiederaufnehmbar**:
Nach einem Crash ist der Zielbaum nie „halb neu, halb weg“ ohne dass ein Journal existiert,
das ihn auf den Ausgangsstand zurücksetzt oder zu Ende bringt.

### 4A. Journal + Backups statt sofortigem Löschen

- [ ] Journal `/.factory-apply-staging/<taskId>/journal.json` (im bereits vorhandenen
      Staging-Verzeichnis, damit es im selben Dateisystem liegt): je Eintrag
      `{path, action, backup, state}` mit `pending → backed_up → applied`, dazu globale Phase
      (`prepare → commit → done`). Nach jeder Zustandsänderung: schreiben + `os.fsync`
      (Verzeichnis-`fsync` wo unterstützt; unter Windows No-op).
- [ ] Prepare-Phase: alle Writes stagen (wie heute), für jeden Eintrag mit existierendem Ziel
      das Original per `os.replace(dest, backup)` **verschieben statt löschen/überschreiben**
      — auch bei Deletes (Delete = „in Backup verschieben“, kein `unlink` mehr im Apply-Pfad).
      Neu erstellte Parent-Verzeichnisse werden journaliert (für Rollback-Leerung).
- [ ] Commit-Phase: Writes per `os.replace(staged, dest)` — **ohne** vorheriges `unlink`
      (`os.replace` ersetzt atomar auf demselben Dateisystem; Staging liegt im Target,
      `st_dev`-Gleichheit wird explizit geprüft, sonst harter Fehler vor jeder Mutation).
- [ ] Abschluss: Journal-Phase `done` schreiben, erst dann Staging/Backups löschen.
      Schlägt das Löschen fehl, ist das unkritisch (nächster Cleanup-Lauf, Phase 5B, räumt auf).

### 4B. Recovery

- [ ] `orchestrator.apply --recover <taskId>` (und automatische Prüfung vorhandener Journals
      beim nächsten Apply auf dasselbe Target): Phase `< commit` → Rollback aus Backups
      (Backups zurück-`os.replace`, neu angelegte Ziele entfernen, erstellte leere Verzeichnisse
      entfernen); Phase `commit/done` → Aufräumen wie im Erfolgsfall. Recovery ist idempotent.
- [ ] Sichtbarkeit: Journal des letzten fehlgeschlagenen Applies wird im Monitor als
      „apply incomplete — recoverable“ angezeigt (reine Projektion aus dem Journal-Dateistand,
      keine neue Evidence) und im CLI-Ausgang als `ApplyError` mit Recovery-Hinweis.

### 4C. Crash-Injection-Tests (Herzstück)

- [ ] Parametrisierter Test: Mutable Eintragszahl (Writes, Deletes, Symlink, neuer Unterordner);
      Fehler-Injektion nach der *n*-ten Mutation für jedes *n* (Monkeypatch auf
      `os.replace`/`Path.unlink`-Ersatz). Assertions: vor Recovery existiert ein Journal;
      nach `--recover` ist der Baum **bitweise der alte** (Hashes + Existenz), nie eine Mischung;
      zweites `--recover` ist No-op; Erfolgslauf hinterlässt kein Journal und keine Backups.
- [ ] Bestehende Apply-Tests (Baseline-Konflikt, Symlink-Escape, Human-Approval-Bindung,
      Dry-Run) bleiben unverändert grün — Dry-Run schreibt auch kein Journal.

**Abnahme:** Crash-Test-Matrix grün; `grep` findet kein `unlink` auf Zielpfade mehr im
Nicht-Recovery-Pfad; Threat-Model-Abschnitt „Apply“ auf den Journal-Stand aktualisiert
(„nicht crash-atomar“ → „journaliert, rollback-fähig, nicht transaktional“).

## Phase 5: Betrieb ehrlich machen (Punkt 8) — 3–4 PT

### 5A. Logging vereinheitlichen (prints → logger, außer Operator-Ausgabe)

- [ ] Vorlage ist das vorhandene Muster in `worker.py`/`notifications.py`:
      Modullogger + zentrales `basicConfig` je Entrypoint (`main.py`, `serve.py`, `worker.py`),
      Format `%(levelname)s %(name)s: %(message)s`, Level aus `FACTORY_LOG_LEVEL` (Default INFO).
- [ ] Ersetzen: `pipeline.py` (Preflight-/Triage-Warnungen → `logger.warning`),
      `agents/*` (Rest-`print`s), `monitor/*`. **Bleibt `print`:** `_print_result` in `main.py`
      (das ist Operator-Ausgabe, kein Log) und der Apply-Dry-Run-Listendruck.
- [ ] Kein strukturiertes/JSON-Logging und kein Metrik-System im MVP — explizites Nicht-Ziel;
      Laufzeiten stehen bereits in den Event-Zeitstempeln.

**Abnahme:** `grep -rn "print(" agents orchestrator monitor events` trifft nur noch die
ausdrücklich erlaubten Stellen; ein Test prüft das Triage-Warnungs-Logging per `caplog`.

### 5B. Cleanup-Kommando

- [ ] Neu: `python -m orchestrator.cleanup --older-than-days N [--dry-run]` (Default: Dry-Run;
      ohne `--dry-run` erst nach Bestätigung-Flag). Räumt ausschließlich:
      abgeschlossene Läufe (settled, nicht aktiv) mit `state.json`/Register-Nachweis älter als *N* Tage —
      Worktrees (`remove_worktree` + `git worktree prune` aus `worktree.py` wiederverwenden),
      `_runs/<taskId>.{log,json}`, verwaiste `_tickets/`, Apply-Journals aus Phase 4 mit Phase `done`.
- [ ] Niemals löschen: aktive Läufe, `_meta/<taskId>/receipt.json` abgeschlossener Läufe
      (wird für Apply gebraucht) — außer mit einem separaten, expliziten `--include-receipts`.
      Der Monitor-Delete bleibt der feingranulare Einzelweg und ändert sich nicht.
- [ ] `mise`-Task `cleanup`; Tests mit `tmp_path` und gesetzten mtimes (kein Sleep), aktiv vs. settled.

**Abnahme:** Dry-Run-Liste deckt sich mit der gelöschten Menge; aktiver Lauf wird nie angetastet
(negativer Test).

### 5C. Plattform-Wahrheit: Windows-CI oder Claim zurücknehmen

- [ ] **Entscheidung zu Beginn von 5C** (Operator): Entweder Windows-Job in `ci.yml`
      (nur Fast-Suite, `windows-latest`, Timeout 20 Min, nicht blockierend im ersten Monat)
      **plus** Code-Fixes an den Signal-Stellen (`sandbox._kill_group`, `runs._signal_group`:
      `start_new_session` vs. `CREATE_NEW_PROCESS_GROUP`, `SIGSTOP`-Guard ist schon vorhanden),
      oder der README-Satz „läuft auf Linux, macOS und Windows“ wird auf
      „Linux/macOS; Windows experimentell“ zurückgenommen.
- [ ] Unabhängig davon die zwei hier beobachteten Umgebungs-Fragilitäten in den Tests beheben:
      Sandbox-Timeout-Test darf Zombie-Prozesse nicht per `os.kill(pid, 0)` als „lebendig“
      werten (auf `/proc/<pid>/stat`-State `Z` prüfen bzw. reapen); Pause/Resume-Test ohne
      externe `ps`-Abhängigkeit (Fallback `/proc`, sonst `skip` mit Begründung).

**Abnahme:** Entweder grüner Windows-Fast-Job in CI oder korrigierte README-Aussage;
beide fragilen Tests laufen in der minimalen Linux-Container-Umgebung ohne `ps` grün.

## Phase 6: Scope-Freeze dauerhaft machen (Punkt 7, Rest) — 0,5 PT

- [ ] In `AGENTS.md` (Working Rules) verankern: Neue Event-Typen, Agenten-Rollen oder
      Launch-Wege nur mit Spec in `docs/superpowers/specs/` **und** Eintrag im Threat Model;
      Entrypoint-Zahl ist eingefroren (CLI, Worker, Monitor-Subprocess — alle über `RunSpec`).
- [ ] Dashboard/Notifier/Scaffolding als „Wartungsmodus“ kennzeichnen: bis zum MVP-Release
      nur Bugfixes daran (vermerkt in `AGENTS.md`), damit Fläche nicht weiter wächst,
      bevor Punkte 1–3 je nach Zielbild angegangen werden.

## Teststrategie je Phase

| Phase | Pflichtläufe |
|---|---|
| 0 | `check_ratchets.py` informativ; Suite unverändert |
| 1 | Fast-Suite + Coverage-Floors (1D) |
| 2 | Fast-Suite + Golden-argv-Tests; Worker-/Monitor-Tests unverändert |
| 3 | Fast-Suite je Teilschritt; `test:all` nach 3A (Pipeline/Resume) und 3B (Monitor-Routen) |
| 4 | `test_apply.py` inkl. Crash-Matrix; `test:all` |
| 5 | Fast-Suite; Cleanup-Tests; optional Windows-Fast-Job (5C) |

## Risiken

| Risiko | Mitigation |
|---|---|
| Pipeline-Split erzeugt Zirkelimporte zwischen Stage-Modulen und `Pipeline` | Kontext-Objekt (`PipelineContext`) als einzige Übergabe; kein Import der `Pipeline`-Klasse in Stage-Modulen |
| Resume-Bruch durch neue `PipelineState`-Ablage | 1B-Fixture-Test mit altem `state.json`; Serialisierung anfassen erst nach grünem Fixture-Test |
| Monitor-Router ändern HTMX-Partials (Wurzel-/Swap-Regeln) | 3B ist reines Verschieben; bestehende `test_monitor_*` sind der Beweis, keine Template-Anfassung |
| Worker-Legacy-Payloads (`researcher: true`) brechen bei `RunSpec` | Golden-Test in 2A; `parse_command` bleibt die validierende Grenze |
| Apply-Journal verträgt Windows-Rename-Semantik nicht | 5C-Entscheidung vor 4C-Abschluss; `os.replace` ist auf beiden Plattformen der Primitive, nur `fsync` auf Verzeichnissen ist Windows-No-op |
| Ratchets verkommen zu Bürokratie | Nur vier Monolithen + Kern-Module im Scope; Schwellen dürfen nur in eine Richtung wandern |

## Explizit nicht in diesem Plan

- Punkte 1–3 (NATS-Auth/Signaturen, Agenten-Container, Retention/Archiv) — eigener Plan nach Zielentscheid.
- Apply per Git-Commit statt Kopie, Factory-Docker-Image, Metriken/Prometheus, strukturiertes Logging.
- Änderungen an der Monitor-UX oder neue Dashboard-Funktionen.
