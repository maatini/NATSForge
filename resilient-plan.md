# Resilienz und kontrollierte Selbstheilung der Software-Fabrik

**Datum:** 2026-12-16

**Status:** [Recovery v2](docs/superpowers/specs/2026-12-16-recovery-v2.md) für neue
Aufträge implementiert. Keine Freigabe für produktive Läufe. Der Plan beschreibt
auch die noch gesperrten Erweiterungen.

**Folgeplan:** [Gezielte Selbstheilung und dokumentierter Abschluss](docs/superpowers/plans/2026-12-16-selbstheilung-und-abschluss.md) – Diagnose, Lösungswechsel, Stoppgründe und Übergabe auf Basis von Recovery v1.

| Paket | Umsetzungsstand |
|---|---|
| R0 / R1 | Vertrag, lokale Eigentümersperre, auftragsgebundene Frist, Reservierungen, Gate-Codes und Zyklenerkennung umgesetzt. |
| R2 | Schutz vor und nach RED verschärft. **Automatische Tester-Korrektur bleibt gesperrt** bis zum genehmigten Nachfolgevertrag mit unabhängigem Sollnachweis. |
| R3 | Vorhandene Korrektur von Triage und Planner in die Reservierung eingebunden, keine zweite Schleife. |
| R4 | Nur für `implement`, bestätigten Code-Pass und lokalisierbaren Fehler genau eines Pflichtkriteriums in einer geänderten Python-Produktdatei. |
| R5 | Provider- und Wiederanlaufschutz, Worker-Claim, Zielsperre. Keine automatische Übernahme verlorener Prozesse oder offener Apply-Journale. |

Betrieb und Grenzen: [Recovery v2](docs/OPERATIONS.md#recovery-v2). Der Pilot und
die Messung mit echten Modellen stehen aus.

**Ziel:** Behebbare Fehler an die zuständige bestehende Stufe zurückgeben, ohne
Qualitäts-, Integritäts- oder Freigabegrenzen aufzuweichen.

**Nächste Entscheidung:** Soll ein Nachfolgevertrag für R2 freigegeben werden? Der geltende
[Testvertrag v1](docs/superpowers/specs/2026-12-16-test-contract-integrity.md)
schließt automatische Testkorrekturen und zusätzliches Modellbudget aus. Bis zur
Freigabe eines Nachfolgevertrags bleibt der Pomodoro-Befund ein Stopp vor dem
orchestrierten RED-Lauf. Der bestehende Lauf und seine Artefakte bleiben unverändert.

## 1. Ausgangslage

| Bereich | Heute | Lücke |
|---|---|---|
| Triage und Plan | `agents/triage.py` und `agents/planner.py` erlauben standardmäßig je eine Validierungskorrektur. `stages_plan.py` prüft den publizierten Plan erneut gegen Schema und Klassifikation. | Keine durchgängige Zählung über Prozessgrenzen. Eine weitere äußere Schleife würde die Versuche multiplizieren. |
| Tester | `orchestrator/test_contract.py` erkennt bestimmte widersprüchliche Python-Assertions. `stages_plan.py` prüft vor dem eigenen RED-Aufruf und vor dem Lock. | Der erste Konflikt kann die Stufe **vor** dem Vergleich bestehender Tests und außerhalb liegender Dateien beenden. Vor einer Korrektur muss dieser Vergleich stattfinden. |
| Build und Gate | `stages_build.py` prüft geschützte Tests und vergleicht den letzten Fehlerschlüssel mit seinem unmittelbaren Vorgänger. | Nicht jede Ablehnung ist fachlich reparierbar. `_stage_events()` trennt Checkpoints, nicht einzelne Versuche innerhalb einer Stufe. |
| Review | `stages_review.py` wertet zwei getrennte Sitzungen im selben Reviewer-Prozess aus. Es gibt keinen Rücklauf zum Builder. | Die Freigabeprüfung validiert nicht zugleich die Reparaturberechtigung eines abgelehnten Paars. |
| Provider | `agents/harness.py` kann den ganzen Prompt einmal in einer frischen Fallback-Sitzung wiederholen. | Das Leeren des Textsammlers macht Dateiänderungen oder Werkzeugaufrufe nicht rückgängig. |
| Wiederaufnahme | `pipeline.py` speichert abgeschlossene Meilensteine. `worker.py` markiert bei der Prüfung einer erneuten Zustellung einen verschwundenen Vorprozess als `lost`. | Ein Command-Ledger-Eintrag beweist weder exklusiven Besitz noch einen sicheren Wiederaufnahmepunkt. |

## 2. Sicherheitsgrenzen und Nicht-Ziele

1. Der Auftrag bleibt gebunden: Ticket, Abnahmekriterien, Klassifikation, Strategie,
   Basis-Commit, Testkommando, Schreibbereiche und Modellrouting nicht verändern.
   Unklare Anforderungen benötigen eine Operatorentscheidung.
2. Keine Entsperrung von Tests. Nach dem ersten Lock erfordern Testkorrekturen einen
   neuen autorisierten Auftrag. Keine fremden Änderungen durch neue Hashes legitimieren.
3. Nur vom Auftrag erlaubte Änderungen innerhalb eines reservierten Versuchs sind
   zulässig. Unerwartete Änderungen, fehlende Nachweise und unklarer Zustand stoppen.
4. Jede Builder-Reparatur erfordert ein neues Gate und bei Erfolg ein neues vollständiges
   Review-Paar. **Keine Reparatur ab Receipt, Siegel oder begonnenem Apply.**
5. Keine Selbstmodifikation der Fabrik, automatische Paket-/Systemreparatur,
   Änderung von Zugangsdaten, Abschwächung von Assertions oder Umgehung des Gates.
6. Keine neuen Rollen, Strategien, Startwege oder UI-Funktionen. CLI, Worker und
   Monitor-Subprozess verwenden weiterhin `orchestrator/run_spec.py`.
7. Bestehende Eventtypen nur gemäß Schema und Semantik verwenden. Keine Umdeutung
   von `factory.repair.started` für Planner oder Tester. Reicht der Eventvertrag
   nicht aus, bleibt der betroffene Pfad bis zur gesonderten Freigabe gesperrt.
8. Kein Commit/Push/Merge, Host-UI-Start, Live-Modelllauf oder Zielprojekt-Apply
   ohne das jeweils erforderliche ausdrückliche Operator-GO.
9. Prozessregeln sind keine OS-Sandbox. Hashes authentifizieren weder lokale Dateien
   noch NATS-Publisher. Transiente Änderungen zwischen Prüfpunkten bleiben eine Grenze.

## 3. Gemeinsames Entscheidungsmodell

Die zentrale Policy (z. B. `orchestrator/recovery.py`) entscheidet deterministisch.
Sie verwendet typisierte Befunde der zuständigen Guards, keine Stichwortsuche in
Modellantworten, Logs oder `reason`. Feedback begrenzen, vertrauliche Daten entfernen
und als nicht vertrauenswürdigen Inhalt übergeben. Es verleiht keine Rechte.

**Vorrang:** Erst Auftrag, Besitz, Integrität, Evidence und Abbruchsignal prüfen.
Dann Strategie, Fehlerklasse, Fortschritt und Restbudget prüfen. Sind nicht alle
Voraussetzungen erfüllt, erfolgt kein weiterer Aufruf. Ein zusätzlicher fachlicher
Fehler darf eine Schutzverletzung nicht verdecken.

| Befund | Vorgesehene Reaktion | Voraussetzung oder Stoppgrund |
|---|---|---|
| Ungültiges Planformat | Bestehende Planner-Korrektur nutzen | Nur Validatorbefund; keine Umklassifizierung |
| Testkonflikt vor RED und Lock | Unter v1 Stopp; unter Nachfolgevertrag höchstens eine Tester-Korrektur | Unabhängig belegtes Sollverhalten und begrenzte Änderung gemäß R2 |
| Fachlicher Gate-Fehler | Builder-Reparatur | Aktueller Verifier-Befund, unveränderter Schutz und Restbudget |
| Konkreter Code-/Abnahmefehler im Review | Builder → Gate → neues Review-Paar | Vollständig gebundene, eindeutig reparierbare Ablehnung gemäß R4 |
| Gültiges `needs_human` im Review | Bestehender Entscheidungsweg | Kein Pass, kein Builder, kein automatisches Apply |
| `unavailable`, fehlendes oder ungültiges Review | Keine Freigabe | Nur bei separat belegter vorübergehender Störung technische Wiederholung gemäß R5 |
| Vorübergehender Provider-/Transportfehler | Begrenzter Retry oder Fallback | Nur bei sicherem Wiederholungspunkt, nicht bei unklaren Seiteneffekten |
| Prozessverlust oder unbestätigte Publikation | Besitz, Checkpoint und Evidence abgleichen | Kein blindes Wiederholen von Start, Agent oder Apply |
| Unklare Anforderung, Integritätsfehler, fehlende Pflichtnachweise oder unbekannte Ursache | Diagnostizierter Stopp | Kein automatisches Aufweichen, Zurücksetzen oder Neusiegeln |

**Geltungsbereich für den ersten Ausbau:** Neue fachliche Rückläufe zunächst nur
für `implement`. `docs` behält das Contract-Gate, `refactor` die Baseline-Regeln.
`test-only` und `research-only` bleiben Output-Workflows ohne Builder, Review oder
Apply; `reject` und eine Triage-Eskalation starten keine Recovery. Bestehende
Validierungskorrekturen bleiben von neuen Reparaturrechten getrennt.

### Budgets und Fortschritt

Vorschlag für R0; bis zur Freigabe keine zusätzlichen Aufrufe:

- Triage und Planner: je **eine** Formatkorrektur insgesamt, nicht pro Neustart.
  Tester: **null** unter v1, höchstens **eine** nach Freigabe von R2.
- Builder: Erstversuch plus höchstens `effective_max_repairs` weitere Versuche
  (Klassenwert oder explizites `--max-repairs`, auch `0`). Gate- und Review-Rückläufe
  teilen diesen Zähler. Ein manueller Folgeauftrag
  (`repairOf`, `attempt: 0`) ist kein automatischer Retry.
- Technische Versuche separat begrenzen. Vor R5 keine neue äußere Retry-Schleife.
  Fallbacks und beide Review-Aufrufe in die Gesamtrechnung einbeziehen. Die beiden
  Perspektiven teilen weiter das Turn-Budget und das Timeout einer Review-Runde.
- R0 definiert pro Workflow feste Obergrenzen für SDK-Sitzungen, Turns und Laufzeit
  inklusive Wartezeiten. Vor der Triage geltende Grenzen und nach der Triage
  aufgelöste Werte unterscheiden. Ein Stufen-Timeout ist keine Gesamtdeadline.
  Keine harte Kostengarantie oder Zählung unsichtbarer SDK-Netzwerkversuche behaupten.
- Fachlichen Fortschritt anhand von Stufe, relevanten Artefakthashes und stabiler
  Fehlerklasse/-diagnose bewerten. `failure_key()` als Ausgangspunkt nutzen; keine
  Zeitstempel, Versuchs- oder Runden-IDs einrechnen. Alle bisherigen Schlüssel prüfen:
  A → A und A → B → A stoppen, derselbe Fehler bei verändertem Code nicht zwingend.
  Technische Ausfälle ohne fachliches Ergebnis separat zählen.
- Reservierte Versuche zählen auch nach Absturz. Resume verlängert keine Deadline,
  leert keine Historie und setzt keinen Zähler zurück.

## 4. Arbeitspakete und Reihenfolge

### R0 — Recovery-Vertrag und Testbaseline

Vor Verhaltensänderungen eine Spec unter `docs/superpowers/specs/` und den passenden
Threat-Model-Eintrag erstellen. Folgende Entscheidungen müssen überprüfbar vorliegen:

- **Vertrag:** Version, erlaubte Strategien, Fehlercodes, Übergänge, Budgetwerte und
  Abbruchregeln festlegen. Policy und Grenzen über `checkpoint.order_record()` und
  `orderHash` binden. Für R2 eine neue `testContractVersion` und einen unabhängigen
  Abnahmebeleg verlangen. Keine Aktivierung durch nachträgliche Defaults.
- **Kompatibilität:** Alte Checkpoints bleiben inspizierbar. Inkompatible offene
  Aufträge benötigen eine neue Task-ID. Auch ältere Worker müssen neue Zustände
  ablehnen. Versiegelte Legacy-Receipts nicht umschreiben oder neu interpretieren.
- **Evidence:** Für jeden Versuch Ursache, Identität, Budgetverbrauch, Ergebnis
  und Invalidierung den zulässigen Events und Checkpoint-Feldern zuordnen.
  `factory.gate.rejected` allein reicht nicht: Auch der Orchestrator publiziert
  es bei Planner-/Tester-Fehlern. Kein paralleler Evidence-Store; der Monitor
  bleibt reine Projektion. Schemaänderungen separat entscheiden.
- **Baseline:** Vorhandene Tests für Planner-Retry, Testkonflikt, Lock-Schutz,
  Split-Review, Resume und Apply sichern. Nur fehlende Regressionen ergänzen.

**Abnahme:** Geschlossene Entscheidungsmatrix einschließlich Negativfällen,
Budgetrechnung, Absturzpunkten und Kompatibilität. Ohne ausreichenden Beleg
bleibt der jeweilige Rücklauf deaktiviert; andere Pakete können separat weiterlaufen.

### R1 — Zentrale Policy und dauerhafte Versuchsverwaltung

**Bereiche:** `orchestrator/policy.py`, `pipeline_state.py`, `checkpoint.py`,
`pipeline_setup.py`, `pipeline_context.py`, `pipeline.py`, `agents/harness.py`.

1. Reine Entscheidung von Ausführung trennen. Bestehende Guards wiederverwenden.
   Exklusiven Zugriff pro Task schon vor der ersten Reservierung sicherstellen;
   atomarer Dateiersatz allein verhindert keine konkurrierenden Starts.
2. `bereit → reserviert → Ergebnis geprüft → abgeschlossen oder gestoppt`:
   Vor Aufruf ID, Stufe, Eingabe-Hashes, Evidence-Grenze, Verbrauch und Deadline
   atomar im validierten Checkpoint speichern. Interne Agentenaufrufe vorab
   begrenzen und reservieren, wenn sie nicht einzeln beobachtbar sind.
3. Den letzten abgeschlossenen Meilenstein und seinen Worktree-Hash **nicht** durch
   einen Zwischenstand ersetzen. Beim Resume zuerst Auftrag, Sidecars, Worktree,
   Evidence-Präfix und offene Reservierung prüfen. Unbestätigte Ausführung nicht
   erneut starten. Bei widersprüchlichem oder verändertem Stand sicher stoppen.
4. Pro Versuch frische, eindeutig zugeordnete Evidence verlangen. Ein früheres
   `plan.published`, Gate oder Review derselben Stufe genügt nicht. Bei verlorenem
   Ack Identität und Inhalt abgleichen; abweichende Dubletten sperren.
5. Einen fachlichen Gate-Fehler von Prozessabbruch, Verifier-Crash, fehlendem
   Testkommando, pytest-Exit 5, fehlendem Ergebnis und Integritätsfehler trennen.
   Nur der erste Fall berechtigt zur Builder-Reparatur. Keine Ableitung allein
   aus Exitcode oder Fehlermeldung. Schutzprüfungen vor und nach jedem Versuch.
6. Interne Rückläufe nicht mit `_reject()` oder `factory.task.completed` als final
   melden. Einen endgültigen Stopp auch bei erneutem Aufruf derselben Task-ID
   durchsetzen. Offene Completion zuerst gemäß bestehendem Protokoll abgleichen.

**Abnahme:** Ohne bestätigte Reservierung kein Start. Kein altes Ergebnis ersetzt
fehlende Evidence. Weder Resume noch parallele Starts vervielfachen Budgets.

### R2 — Tester-Korrektur vor dem Lock (bis zum Nachfolgevertrag gesperrt)

**Bereiche:** `orchestrator/stages_plan.py`, `test_contract.py`, `target_contract.py`,
`agents/tester.py`, gemeinsame Schreib-Guards in `agents/harness.py`.

- Bestehende Pomodoro-Fixture in `tests/test_test_contract_pipeline.py` erweitern:
  `"Sitzung" not in parsed.text` widerspricht
  `"Noch keine abgeschlossenen Sitzungen" in parsed.text`. Der Scanner zeigt den
  Konflikt, **nicht**, welche Aussage gilt.
- Vor dem ersten Tester die ursprünglichen Worktree- und Test-Snapshots sichern.
  Nach jedem Versuch **vor** Rückgabe an den Tester und vor dem orchestrierten RED
  Schreibbereiche, bestehende Tests und gebundene Eingaben prüfen. Auch bei einem
  Konflikt keine neue Baseline bilden. Keine pauschale Rücksetzung oder Löschung.
- Erster Umfang: nur neue Python-Tests unter engen `write_roots` mit eingebautem
  pytest-Vertrag. Keine automatische Korrektur bestehender Dateien, auch nicht
  von `mutable_existing`; deren reguläre Ausnahme bleibt unverändert. Kein Rücklauf
  bei `.` als Wurzel, unlesbaren Dateien, Analysegrenzen oder Befunden nach RED.
- Nur bei einem konkreten Konflikt **und** unabhängig bestätigter Sollprüfung eine
  frische Tester-Sitzung mit Auftrag, Plan, erlaubten Stellen und Diagnose starten.
  R0 muss den maschinell prüfbaren Bezug zum bestätigten Kriterium festlegen,
  etwa eine vorab bestätigte Soll-Assertion für den betroffenen Fall. Fehlt dieser
  Bezug wie bei einem bloßen Teilstringbefund, bleibt es beim Stopp.
- Änderung auf den bestätigten Ersatz beschränken. Unveränderte übrige Prüfungen
  und Testdateien nachweisen. Löschung, `skip`/`xfail`, triviale Assertions oder
  geänderte Fixtures sperren. AST-Scan, Testanzahl und RED allein belegen keine
  fachliche Gleichwertigkeit. Der Tester kann derzeit selbst Tests ausführen;
  die Reihenfolge der Orchestrator-Prüfungen ist keine Ausführungssandbox.
- Konsistenz erneut prüfen, frisches RED nach `red_rejection()` verlangen, danach
  Integrität und Konsistenz nochmals prüfen. Erst dann Changeset publizieren, Lock
  einmalig schreiben und beim Meilenstein `test` binden. Vorhandener, ungebundener
  Lock nach Absturz: Stopp statt Überschreiben.

**Abnahme:** Mit bestätigtem Soll genau eine zulässige Korrektur, danach frisches
RED und Lock vor dem ersten Builder. Ohne Soll, bei wiederholtem Konflikt oder
Schutzverletzung kein Builder. Der v1-Negativtest bleibt erhalten.

### R3 — Bestehende Planner-Korrektur einbinden

**Bereiche:** `agents/planner.py`, `agents/plan_schema.py`, `orchestrator/stages_plan.py`.

- `--planner-retries` an das reservierte Restbudget binden. Keine zweite Schleife
  um `_plan()`. Vorhandene Validatorbefunde nutzen; Auftrag, Triage und optionale
  Recherche unverändert übergeben. Keine neue Strategie aus dem Plan ableiten.
- Nur ein erfolgreich beendeter Prozess mit aktueller Publikation und passendem
  Planartefakt genügt. `validate_plan()` sowie `task_class` und `architecture`
  gegen die gespeicherte Klassifikation prüfen. Abweichung oder Unklarheit stoppt.

**Abnahme:** Ungültig → gültig benötigt zwei fachliche Planner-Aufrufe, ungültig →
ungültig keinen dritten, auch nicht nach Resume. Folgephasen nur nach gültigem Plan.

### R4 — Review-Rücklauf zum Builder

**Bereiche:** `orchestrator/stages_review.py`, `stages_build.py`, `pipeline.py`,
`review_pair.py`, `sealing.py`, `evidence.py`, `events/review_pair.py`.

- `checked_review()` prüft derzeit nur `passed` und `needs_human`; `bound_pair()`
  akzeptiert kein `rejected`. Gemeinsame Bindungsprüfung von der Freigabeentscheidung
  trennen. Eine gültige Ablehnung darf **niemals** als Freigabe gelten.
- Vollständiges `split-v1`-Paar gegen Task, Runde, aktuellen Gate-Pass, Basis,
  Changeset, Vertrags-Hash, Kriterien und Ergebnisse prüfen. Nur bei eindeutigem,
  strukturiert belegtem Produktfehler im Auftrag zurückgeben. Freitext, ein bloßes
  `FAILED` oder ein Gesamt-`rejected` genügen nicht. Gleichzeitiges `needs_human`
  oder verpflichtendes `NOT_VERIFIED` sperrt den Rücklauf trotz Ablehnungspriorität.
- Vor Abschluss der Review-Stufe die Rückkehr zum Builder als eigenen Versuch
  reservieren und alte Freigaben nachvollziehbar entwerten. Kein Zurücksetzen von
  `state.stage`, kein Überspringen von `next_stage()` durch manipulierte Zustände.
  Bei unbestätigter Invalidierung darf kein Builder starten.
- Gemeinsames Builder-Budget und unveränderten Lock prüfen. Nach Reparatur neues
  Gate mit neuer Event-ID, bei Erfolg zwei frische Sitzungen mit neuer `roundId`.
  Beide sehen dieselben Prüfgrundlagen, weder Peer-Urteil noch Reparaturdialog.
  Keine alten Teilurteile übernehmen, auch nicht bei identischem Changeset-Hash.
- Nur die letzte gültige Runde darf zum Receipt und Siegel führen. Ein vollständig
  gebundenes `needs_human` bleibt ein ausstehender Entscheid, niemals ein Auto-Pass.
  Offline-Apply kann spätere NATS-Events nicht sehen; deshalb kein Rücklauf nach Receipt.

**Abnahme:** Ablehnung → Reparatur → neues Gate → zwei Passes → Siegel. Falsche
Bindung, gemischte Eskalation, fehlender Reparaturbeleg oder ausgeschöpftes Budget
führen zu keinem weiteren Builder-Aufruf.

### R5 — Technische Recovery und sichere Wiederaufnahme

**Bereiche:** `agents/harness.py`, `orchestrator/pipeline_events.py`, `pipeline_setup.py`,
`worker.py`, `command_ledger.py`, `apply.py`.

- **Provider:** Vorübergehende Störung, dauerhafte Fehlkonfiguration und unklare
  Ausführung trennen. Kein Retry mit denselben ungültigen Zugangsdaten. Nur explizit
  konfigurierter Fallback innerhalb der Policy. Begrenztes Backoff mit Deadline und
  Abbruchsignal; Uhr, Sleep und Zufall für Tests injizieren.
- **Seiteneffekte:** Schon R1 muss einen blinden Fallback nach Schreibzugriffen
  ausschließen. Nur nachweislich sichere Aufrufe wiederholen. Bei Wiederholung
  einer abgebrochenen Review-Runde beide Perspektiven neu prüfen; keine Teilfreigabe.
- **Worker:** Command-ID, Task-ID, Startbestätigung und Ledger mit Checkpoint und
  Evidence abgleichen. Auch bei abgelaufenem Ledger-Eintrag keine Doppelstarts.
  Besitz und Prozessidentität über alle Startwege prüfen; PID allein genügt nicht.
  Überlebende Kindprozesse und explizite Abbrüche berücksichtigen. Automatisch nur
  an bestätigten Stufengrenzen fortsetzen, sonst `lost` bzw. diagnostizierter Stopp.
- **Apply:** Ein Schreiber pro Ziel. Bei `applying` nur den bestehenden Ziel-/Receipt-
  Abgleich nutzen. Offene Journale gemäß [Betriebsanleitung](docs/OPERATIONS.md#abgebrochenes-apply)
  behandeln; kein generischer Retry um `apply_changes`, keine automatische Bereinigung
  bei unklarem Zustand. Ein bestätigtes Apply nicht wiederholen.

**Abnahme:** Kontrollierter technischer Retry ohne Budgetreset. Kein Doppelstart bei
Redelivery, kein Neustart nach Abbruch, keine zweite Übernahme und keine Fortsetzung
bei unklaren Seiteneffekten.

## 5. Prüfstrategie und verbindliche Abnahmematrix

Jede Verhaltensänderung beginnt mit einer fehlschlagenden Regression. Bestehende
Fakes nutzen; Unit-Tests bleiben NATS-frei. Fehler gezielt injizieren. Bei geänderten
Agentenargumenten auch die echten Parser gemäß `tests/test_agent_effort.py` prüfen.

| Paket | Szenario | Erwartung |
|---|---|---|
| R1 | `--max-repairs 0`; danach dieselbe Task-ID | Nur Erstversuch, kein Gate- oder Review-Rücklauf |
| R1 | A → A oder A → B → A über Resume; gleiche Diagnose bei neuem Code | Zyklus stoppt; neuer Zustand nur innerhalb des Restbudgets |
| R1 | Aktueller Verifier ohne Event nach früherem Gate; Crash oder pytest-Exit 5 | Kein alter Pass, keine fachliche Reparatur |
| R1 | Absturz vor/nach Reservierung, Publikation oder Ack; manipulierte Limits | Kein ungezählter Start, keine doppelte Freigabe, keine Budgetausweitung |
| R2 | Pomodoro unter v1 / ohne Soll / mit bestätigtem Ersatz im neuen Vertrag | Stopp / Stopp / genau eine Korrektur mit frischem RED und Lock |
| R2 | Konflikt plus Fremdänderung, entfernte Prüfung, Lock vorhanden oder getauscht | Schutzstopp, keine neue Baseline, kein Builder |
| R3 | Ungültiger Plan, altes Plan-Event oder abweichende Klassifikation | Nur Formatkorrektur; kein Weiterlauf mit altem oder abweichendem Plan |
| R4 | Eine Gate-Reparatur verbraucht das letzte Budget, danach Review-Ablehnung | Kein weiterer Builder; altes Gate und Teil-Pass geben nichts frei |
| R4 | Gültiger Rücklauf, gleiche Dateihashes, alte Gate-ID oder alte Runde | Nur frische, zueinander passende Nachweise gelten |
| R4 | Manipuliertes Paar, `unavailable`, gemischte Eskalation oder Abschwächungswunsch | Kein Builder und keine automatische Freigabe |
| R5 | Providerfehler vor Werkzeugaufruf / nach Schreibzugriff / bei Abbruch | Nur im ersten Fall begrenzte technische Wiederholung möglich |
| R5 | Redelivery, PID-Wiederverwendung, überlebendes Kind, zwei Startwege | Höchstens ein Besitzer; bei Zweifel kein Start |
| R5 | Offenes Apply-Journal, unbestätigte oder bereits bestätigte Übernahme | Ziel und Receipt abgleichen oder eskalieren, kein blindes Apply |
| Alle | Inkompatibler Checkpoint, Output-Workflow, Triage-Stopp | Keine Migration, keine zusätzlichen Stufen oder Rechte |

Zusätzlich isolierte NATS-Integration für Replay, Redelivery und unterbrochene
Evidence-Publikation sowie vorhandene Apply-Recovery-Tests ausführen. Replay und
Monitor dürfen Zwischenzustände nicht als fertige Freigabe interpretieren.

Vor Abschluss jedes implementierten Pakets:

```text
mise run lint
mise run typecheck
mise run test
```

Vor Gesamtfreigabe zusätzlich `mise run coverage`, `mise run test:all`,
`mise exec -- python scripts/check_ratchets.py` und `git diff --check`.
Coverage-Floor gemäß Projektkonfiguration (derzeit 85 %); Autorisierungs-,
Invalidierungs- und Resume-Zweige gezielt testen. Modul-/Funktionsratchets einhalten.

**Umgebung:** Die mit macOS geteilte `/work/.venv` nicht ersetzen. Container-Tests
über mise in isolierter Linux-Umgebung ausführen. Fremde Sessionänderungen erhalten.

## 6. Einführung, Messung und Abschlusskriterien

- **R0 → R1** ist Voraussetzung für alle neuen Rückläufe. **R2** hat fachliche
  Priorität, bleibt aber ohne genehmigten Testvertrag und Sollnachweis gesperrt.
  **R3** kann unabhängig von R2 nach R1 erfolgen. **R4** benötigt zusätzlich den
  Nachweis für reparierbare Ablehnungen. **R5** aktiviert technische Wiederaufnahme
  zuletzt. Absturz- und Negativtests gehören bereits in jedes einzelne Paket.
- Nur ausdrücklich kompatible, neu gebundene Aufträge aktivieren. Erst Fake-Szenarien
  und isolierte Integration abnehmen. Echte Modellläufe nur mit separatem Operator-GO;
  synthetische Ergebnisse belegen keine fachliche Qualität realer Korrekturen.
- Im autorisierten Pilot pro Fehlerklasse zählen: berechtigte Fälle, Versuche,
  unabhängig bestätigte Korrekturen, Fehlzuordnungen, zusätzliche Laufzeit/Aufrufe
  und verbleibende Operatorfälle. Keine Erfolgsquote ohne tatsächliche Messung.
- Rollback: keine neuen Recovery-Aufträge starten. Bereits gebundene Aufträge nicht
  still auf alte Semantik umstellen; inkompatible laufende Aufträge sicher stoppen.

**Gesamtabnahme:** Für jede freigegebene Fehlerklasse müssen Erfolgsweg, begrenzter
Fehlschlag und Schutzstopp reproduzierbar sein. Nicht freigegebene Klassen bleiben
nachweisbar gesperrt. Kein Erfolg durch schwächere Tests, ausgelassene Reviews,
alte Freigaben oder zusätzliche Rechte.

## 7. Referenzen

- [Projektregeln](AGENTS.md) und [Threat Model](docs/THREAT-MODEL.md)
- [MVP-Härtungsplan](docs/superpowers/plans/2026-12-11-mvp-plan-punkte-4-8.md)
- [Testvertragsprüfung v1](docs/superpowers/specs/2026-12-16-test-contract-integrity.md)
- [Split Review v1](docs/superpowers/specs/2026-12-16-split-review-v1.md)
- [Zielprojekt und Testvertrag](docs/TARGET-CONTRACT.md) und [Recovery-Betrieb](docs/OPERATIONS.md)
