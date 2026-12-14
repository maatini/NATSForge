# NATSForge · Greenfield-RED-Gate und Planner-Duplikat beheben

**Stand 14.12.2026 · Status: umgesetzt**

Ausgangspunkt ist der gescheiterte `implement`-Lauf
`e2a34f1c-49be-44a2-abcf-63f5d3494479`:

- Der Tester legte `tests/test_timer.py` und `tests/test_app.py` an. Beide
  importieren auf Modulebene das noch nicht existierende Paket `pomodoro`.
- Pytest brach in der Collection mit Exit 2 ab. Der Hook verwarf beide Fehler,
  weil `_direct_missing_import()` nur fehlende Symbole aus bereits existierenden
  lokalen Modulen akzeptiert. Der Lauf endete mit
  `tester did not leave failing tests (pytest exit 2: interrupted or no
  verified missing implementation in a new test)`.
- Zusätzlich steht im Planner-Sidecar `plan.md` der komplette Plan doppelt.
  `agents/planner.py` sammelt sowohl `AssistantMessage`-Textblöcke als auch
  `ResultMessage.result`; das SDK liefert den finalen Text offenbar in beiden.
  `validate_plan()` akzeptiert doppelte Pflichtüberschriften.

**Ziel:** Greenfield-Tests mit noch nicht existierenden lokalen Modulen gelten
weiterhin nur bei nachweisbarer geplanter Implementierung als bestätigtes RED;
fehlende Third-Party-Abhängigkeiten, Syntaxfehler und unbezogene Collection-Fehler
bleiben abgelehnt. Planner-Ausgaben enthalten jeden Planinhalt genau einmal.

**Nicht-Ziele:** keine neuen Strategien, Rollen, Event-Typen oder UI-Funktionen;
keine Änderung an `factory.toml`, an Event-Subjects oder am Monitor-UI; keine
Lockerung des Gates für nicht geplante Module.

## Global Constraints

- Test first: zuerst fehlschlagende Regressionstests, dann Implementierung.
- Zentrale Politik bleibt an einer Stelle: RED-Entscheidung in
  `orchestrator/target_contract.py` + `orchestrator/_pytest_hook.py`,
  Agenten-Textsammlung einmal in `agents/harness.py`.
- Kein Vertrauen in freie Testausgaben oder Dateinamen allein: Eine Allowlist
  geplanter neuer Python-Module muss aus dem gebundenen Plan stammen.
- Vor Abschluss: `mise run lint && mise run typecheck && mise run test`.
- Keine Commits/Pushes/Merges und kein Start der Host-UI.

## Dateikarte

| Datei | Änderung |
|---|---|
| `orchestrator/_pytest_hook.py` | Collection-Fehler für fehlende neue Module strukturiert erfassen; bestehende Provenienzprüfung erhalten |
| `orchestrator/target_contract.py` | `_PytestResult`/`_observed_tests` um fehlende Module erweitern; `red_rejection` mit geplanter Allowlist |
| neu `orchestrator/plan_modules.py` | reine Extraktion geplanter neuer Python-Module aus Plan-Markdown |
| `orchestrator/stages_plan.py` | geplante neue Module aus dem Plan ableiten und an `red_rejection` übergeben |
| `agents/harness.py` | gemeinsamer Text-Sammler für Agentenantworten (Assistant-Text bevorzugen, Result nur als Fallback) |
| `agents/planner.py`, `agents/triage.py`, `agents/researcher.py`, `agents/reviewer.py` | gemeinsamen Text-Sammler verwenden |
| `agents/plan_schema.py` | doppelte Pflichtüberschriften als Schemafehler melden |
| `tests/test_target_contract.py` | RED/kein-RED-Matrix für neue Module, Third-Party, Mischfehler, Altverhalten |
| neu `tests/test_plan_modules.py` | Extraktion aus Backtick-Pfaden, Filterung von Tests/Nicht-Python/unsicheren Pfaden |
| `tests/test_pipeline_stages.py` | End-to-End-Stage-Test: Greenfield-Plan erlaubt Builder-Start; nicht geplantes Modul nicht |
| `tests/test_planner_reviewer_agents.py` | Planner dedupliziert Assistant+identischen Result-Text; Result-only bleibt Fallback |
| `tests/test_plan_schema.py` | doppelte Pflichtabschnitte werden abgelehnt |
| `tests/test_harness.py` | kanonische Tests für den gemeinsamen Text-Sammler |
| `docs/TARGET-CONTRACT.md`, `docs/THREAT-MODEL.md` | RED-Provenienz für geplante neue Module und Vertrauensgrenze dokumentieren |

## Phase 0 · Regressionstests zuerst (rot)

- [x] In `tests/test_target_contract.py` echte Pytest-Fälle ergänzen:
  - `from pomodoro.timer import PomodoroTimer` + Verwendung in Testfunktion,
    Paket fehlt, Plan erlaubt `pomodoro.timer` → Exit 2 zählt als RED.
  - derselbe Fall ohne Allowlist oder mit unpassender Allowlist → kein RED.
  - `from missing_dependency import add` + Verwendung, Allowlist enthält nur
    `pomodoro.timer` → kein RED.
  - Mischung aus einem erlaubten neuen Modul und einem unerlaubten
    Collection-Fehler → kein RED.
  - Syntaxfehler, unbenutzter Import, `import missing_dependency` ohne
    Verwendung → kein RED.
  - bestehender Fall `from utils import add` bei vorhandener lokaler Datei
    bleibt ohne Allowlist RED.
- [x] In `tests/test_pipeline_stages.py` den Greenfield-Fall ergänzen:
  Plan nennt `pomodoro/timer.py` in Backticks, Fake-Tester schreibt
  `tests/test_timer.py` mit Top-Level-Import; erwartet wird bestätigtes RED,
  Lock-Datei und Builder-Start. Gegenprobe: Modul nicht im Plan → früher
  Abbruch mit `pytest exit 2`, kein Builder, kein Lock.
- [x] In `tests/test_plan_modules.py` Extraktion und Fail-closed-Fälle testen:
  mehrere Pfade in Backticks, fenced Codeblöcke, doppelte Nennung, Pfade mit
  führendem `./`, absolute Pfade/`..`, Pfade unter `tests`/Write-Roots,
  Nicht-Python-Dateien, bereits existierende Dateien.
- [x] In `tests/test_plan_schema.py` einen Plan mit doppeltem `## Task type`
  bzw. doppelten Pflichtabschnitten ergänzen und Ablehnung erwarten.
- [x] In `tests/test_planner_reviewer_agents.py` einen Fake-SDK-Reply ergänzen,
  der identischen Text erst als `AssistantMessage` und dann als
  `ResultMessage.result` liefert; `plan.md` darf den Text nur einmal enthalten.
  Zusätzlich Result-only-Fallback testen.
- [x] In `tests/test_harness.py` den gemeinsamen Text-Sammler kanonisch testen:
  Assistant-Text vorhanden + gleicher Result-Text → einmal; Assistant-Text
  vorhanden + abweichender Result-Text → Assistant-Text gewinnt; nur Result →
  Result wird genutzt; leere Chunks.
- [x] Gezielt laufen lassen und Rotstand bestätigen:
  `mise run test -- tests/test_target_contract.py tests/test_plan_modules.py tests/test_pipeline_stages.py tests/test_plan_schema.py tests/test_planner_reviewer_agents.py tests/test_harness.py`

## Phase 1 · Greenfield-RED sicher erkennen

### 1A. Hook meldet fehlende Module mit Testbezug

- [x] In `orchestrator/_pytest_hook.py` die bestehende
  `_direct_missing_import()` unverändert für lokale vorhandene Module behalten.
- [x] Neue Helper `_missing_module_import(test, error)` ergänzen:
  - akzeptiert nur `ModuleNotFoundError`/`ImportError` aus einer
    Collection-Phase,
  - bestimmt die Importanweisung am Traceback-Frame im Testfile per AST,
  - erlaubt Top-Level-`ImportFrom` (`level == 0`) oder `Import`,
  - liefert den vollständigen angefragten Dotted-Modulpfad (z. B.
    `pomodoro.timer`, nicht nur das fehlende Top-Level-Präfix `pomodoro`),
  - verlangt, dass der importierte Name in einer `test*`-Funktion verwendet
    wird (gleiche Referenzprüfung wie bei der bestehenden Provenienzregel),
  - ignoriert Treffer außerhalb der Testdatei bzw. bei Syntax-/AST-Fehlern.
- [x] `Findings` erweitert die Berichtsstruktur additiv um
  `missing_modules: [{test: relpath, module: dotted}]`; `collection_errors`
  zählt weiterhin jeden fehlgeschlagenen Collect-Report. Ein Collection-Fehler
  wird entweder als `missing_imports` (bestehender lokaler Symbolfall) oder als
  `missing_modules` (fehlendes neues Modul) erfasst, nie doppelt.

### 1B. Vertrag prüft Allowlist zentral

- [x] In `orchestrator/target_contract.py` `_PytestResult` additiv um
  `missing_modules: frozenset[str]` (oder geordnete Paare Test/Modul) erweitern.
- [x] `_observed_tests()` so anpassen, dass Exit 2 nur dann Tests liefert, wenn
  `collection_errors` vollständig durch `missing_imports` + `missing_modules`
  abgedeckt ist; unbekannte oder gemischte Fehler liefern weiterhin ein leeres
  Set.
- [x] `TargetContract.red_rejection(result, new_tests, planned_modules=())`
  erweitern:
  - Exit 1 bleibt wie heute: fehlgeschlagener Call in einer neuen Testdatei.
  - Exit 2 akzeptiert weiterhin `missing_imports` aus vorhandenen lokalen
    Modulen.
  - Exit 2 akzeptiert neue Module nur, wenn alle erfassten `missing_modules`
    in `planned_modules` liegen und alle betroffenen Testpfade in `new_tests`
    sind.
  - Ohne Allowlist bleibt das bisherige Verhalten (fail closed).
- [x] `confirms_red()` und alle bestehenden Aufrufer kompatibel halten
  (`planned_modules` optional mit Default leer). Reason-Texte für abgelehnte
  Fälle unverändert bzw. um den konkreten ungeplanten Modulnamen ergänzen.

### 1C. Plan-Allowlist deterministisch ableiten

- [x] Neue reine Datei `orchestrator/plan_modules.py`:
  `planned_new_modules(plan_text: str, worktree: Path, *, excluded_roots: Sequence[str] = ()) -> frozenset[str]`.
  - Extrahiert repo-relative Python-Pfade aus Backtick-Tokens und fenced
    Codeblöcken (z. B. `pomodoro/timer.py`).
  - Normalisiert `./`, lehnt absolute Pfade und `..` ab.
  - Konvertiert `a/b.py` → `a.b`, `a/__init__.py` → `a`.
  - Filtert Pfade in `excluded_roots` (Tester-Write-Roots) und bereits
    existierende Dateien im Worktree aus.
  - Keine Heuristik aus freiem Text ohne expliziten Pfad; bei Unsicherheit
    lieber leere Allowlist (fail closed).
- [x] In `orchestrator/stages_plan.py` vor `contract.red_rejection(...)` den
  Plan lesen (fehlender/unlesbarer Plan → leere Allowlist) und
  `planned_modules` mit den Tester-Write-Roots aus dem Vertrag berechnen.
- [x] Im Planner-Systemprompt (`PLANNER_SYSTEM`) präzisieren, dass geplante neue
  Quelldateien als repo-relative Backtick-Pfade genannt werden müssen. Keinen
  neuen Schema-Zwang für bestehende Pläne einführen.

**Abnahme Phase 1:** Ein Plan mit `pomodoro/timer.py` und ein Tester-Test mit
`from pomodoro.timer import PomodoroTimer` bestehen das RED-Gate, der Builder
startet. Ein fehlendes Third-Party-Paket, ein Tippfehler-Modul oder ein
gemischter Collection-Fehler wird weiter abgelehnt. Ohne Planpfad bleibt das
alte fail-closed-Verhalten erhalten.

## Phase 2 · Planner-Duplikat an der Quelle beheben

- [x] In `agents/harness.py` einen gemeinsamen Text-Sammler ergänzen, z. B.
  `AgentText` mit `add_assistant(text)` und `add_result(text)`:
  - Assistant-Texte werden gesammelt und bevorzugt.
  - `ResultMessage.result` wird nur übernommen, wenn noch kein Assistant-Text
    vorhanden ist; ein identischer Result-Text wird nie doppelt angehängt.
  - Leere Texte werden ignoriert.
- [x] `agents/planner.py`, `agents/triage.py`, `agents/researcher.py` und
  `agents/reviewer.py` auf diesen Sammler umstellen. Rollenspezifische
  Parser/Retry-Logik bleibt unverändert; die JSON-Agenten dürfen nicht durch
  doppelte JSON-Dokumente brechen.
- [x] In `agents/plan_schema.py` `_sections()`/`validate_plan()` so anpassen,
  dass mehrfach vorkommende Pflichtüberschriften als Schemafehler gemeldet
  werden (z. B. `duplicate Task type`). Nicht-Pflichtüberschriften dürfen
  weiter mehrfach vorkommen.
- [x] Bestehende Plan-Fixtures prüfen; falls Tests absichtlich doppelte
  Überschriften nutzen, nur dort anpassen, wo kein Duplikat gemeint ist.

**Abnahme Phase 2:** Ein SDK-Reply aus identischem Assistant- und
Result-Text erzeugt exakt eine Planausgabe. Der Result-only-Fallback bleibt
funktionsfähig. Ein manuell doppelter Plan wird vom Schema abgelehnt statt
still akzeptiert.

## Phase 3 · Dokumentation und Abschlussprüfung

- [x] `docs/TARGET-CONTRACT.md` beschreibt: Exit 2 zählt für Python nur bei
  nachgewiesenem lokalem Import (bestehendes Modul mit fehlendem Symbol oder
  aus dem Plan belegtes neues Modul). Third-Party-Fehler und gemischte
  Collection-Fehler bleiben ausgeschlossen.
- [x] `docs/THREAT-MODEL.md` um die Vertrauensgrenze ergänzen: Die
  Modul-Allowlist stammt aus dem Planner-Plan, erweitert nur die RED-Annahme
  für Collection-Fehler und ersetzt weder Testlauf noch Gate.
- [x] Regressionstests der betroffenen Dateien und danach die komplette
  Fast-Suite ausführen:
  `mise run lint && mise run typecheck && mise run test`.
- [ ] Optionalen Nachweis mit dem reproduzierten Ticket-Ablauf führen:
  Tester-Phase mit gleichartigem Greenfield-Plan muss in den Builder
  übergehen; `state.json` darf nicht mehr mit Exit 2 am Tester hängen.
- [x] `git status` prüfen und nur die eigenen Dateien für einen späteren
  Operator-Commit vormerken.

## Akzeptanzkriterien

1. Der reproduzierte Greenfield-Fall (`from pomodoro.timer import ...` bei
   fehlendem Paket, Plan nennt `pomodoro/timer.py`) wird als RED akzeptiert;
   Lock/Changeset entstehen, der Builder startet.
2. Ohne passende Plan-Allowlist bleibt Exit 2 abgelehnt.
3. Fehlende Third-Party-Abhängigkeiten, Syntaxfehler, unbenutzte Importe und
   gemischte Collection-Fehler gelten nie als RED.
4. Bestehende lokale Symbol-Importe (`from utils import add`) funktionieren
   unverändert ohne Allowlist.
5. Planner schreibt den Plan bei identischem Assistant-/Result-Text nur einmal;
   doppelte Pflichtüberschriften lehnt das Schema ab.
6. Ruff, mypy und Fast-Suite sind grün; keine Event-/Schema-/UI-Erweiterung.
