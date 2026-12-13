# NATSForge stabilisieren und Ergebnisqualität messen

**Stand 13.12.2026 · Ausgangspunkt `33aa385` · Status geplant**

Zuerst die vier reproduzierten Fehler schließen. Ein Operator muss erkennen
können, welcher Auftrag ausgeführt wurde, was er geliefert hat und ob ein
geprüfter Stand übernommen werden darf. Anschließend die Zustandslogik
vereinfachen und die fachliche Qualität mit unabhängigen Aufgaben messen.

## Reihenfolge und Aufwand

| Paket | Ergebnis | Abhängigkeit | Personentage |
|---|---|---|---:|
| A1 | Fehlende Versiegelung verhindert Erfolg | sofort | 0,5–1 |
| A2 | Triage läuft vor jeder Recherche | unabhängig von A1 | 0,5–1 |
| A3 | Fehler des Testprozesses belegen kein RED | unabhängig von A1 und A2 | 1–2 |
| A4 | CLI und Monitor bewerten denselben Abschluss konsistent | A1–A3 | 2–3 |
| A5 | Übergreifende Regressionstests und Betriebsdokumentation | A1–A4 | 2–3 |
| B | Zustandslogik konsolidieren und Agentenpfade testen | A abgenommen | 8–14 |
| C | Wiederholbare fachliche Evaluation aufbauen | A abgenommen, parallel zu B möglich | 5–10 |

**Erster Meilenstein nach geschätzt 6–10 Personentagen**, insgesamt
19–34 Personentage Entwicklungsaufwand. Modelllaufzeiten, externe Kosten
und ein Ausbau für Mehrbenutzerbetrieb sind separat zu veranschlagen.
Jedes Paket beginnt mit einem fehlschlagenden Test für den konkreten Befund.
Korrektur und Regressionstest bleiben zusammen überprüfbar.

Bei der Projektanalyse auf macOS mit Python 3.11.18 und lokalem NATS bestanden
984 schnelle Tests und 91 Integrationstests. Die schnelle Suite erreichte
86,92 % Zeilenabdeckung. Ruff, mypy und die Größen- und Coverage-Prüfungen waren grün.
Die zusätzlichen Reproduktionen lagen außerhalb des Repositories. Sie sind
als dauerhafte Tests aufzunehmen. Modellqualität wurde dabei nicht gemessen.

## A · Vier Fehler beheben und gemeinsam abnehmen

### A1 · Erfolg an die abgeschlossene Versiegelung binden

**Befund.** In einem isolierten Test brach `_seal_apply()` bei fehlender
Historie ab. Trotz Zustand `review` meldete `_result()` Exit 0 und die CLI
`Merge allowed: yes`. Eine Dateiübernahme fand dabei nicht statt.

- [ ] In `tests/test_pipeline_stages.py` mit bestandenem Gate und Review
  jeweils fehlenden Task-Ursprung, fehlende Gate-ID und fehlende Review-ID
  simulieren. Den Ablauf bis zum Ergebnis und zur CLI-Ausgabe prüfen.
- [ ] In `orchestrator/stages_review.py` und `orchestrator/pipeline.py`
  das Scheitern der Versiegelung im Ergebnis erhalten. Für einen erfolgreichen
  Merge-Lauf den regulären Abschluss über `sealed` bis `done` verlangen.
  Ein allgemeiner Test auf leeren `reason` wäre falsch, denn auch ein
  bestandenes Gate liefert einen Begründungstext.
- [ ] In `orchestrator/pipeline_setup.py` und `tests/test_pipeline_resume.py`
  die Wiederaufnahme bei `review`, `sealed` und `done` prüfen. Bestehende
  Siegel anhand der gespeicherten Referenzen mit `intact_history` prüfen.
  Abbruch zwischen Receipt, Siegel und Checkpoint abdecken. Bei erneutem
  Aufruf dürfen weder ein zweites Siegel noch doppelte Änderungen entstehen.

**Abnahme.** Fehlt der erforderliche Nachweis, endet der Lauf mit Exit 1,
verständlichem Grund und ohne Freigabe oder Apply-Aufruf. Im regulären
Erfolgsfall passen Receipt, Gate, Review und Siegel zusammen. Ein fehlgeschlagenes
Apply bleibt trotz gültigem Siegel als Fehler erkennbar.

### A2 · Triage vor Recherche erzwingen

**Befund.** Mit `--research-mode on` erreichte die Pipeline direkt aus
`created` die Stufe `research`. Bei automatischer Strategie lief so der
Builder, obwohl der konfigurierte Fake-Triage-Agent `test-only` gewählt hätte.

- [ ] In `tests/test_triage.py` diesen Fall mit `FAKE_TRIAGE_WORK_INTENT=test-only`,
  `strategy="auto"` und `research_mode="on"` reproduzieren. Auch den
  Aufruf mit `--researcher` ohne expliziten Modus testen.
- [ ] In `orchestrator/pipeline.py` optionale Recherche erst nach erfolgreich
  abgeschlossener Triage einplanen. Den aufgelösten Katalogeintrag und die
  Budgets aus `orchestrator/stages_triage.py` verwenden. Die explizite
  Research-Stufe von `research-only` darf nur einmal laufen.
- [ ] `auto` mit und ohne Recherchebedarf, `on`, `off`, einen expliziten
  Strategiehinweis und die Pflichtrecherche bei `research-only` prüfen.
  Bei Eskalation oder ungültiger Klassifikation vor der Recherche stoppen.
  Bei Resume nach Triage oder Recherche bereits quittierte Stufen überspringen.

**Abnahme.** Bei frischem ausführbarem Auftrag steht `triage.decided` vor
dem ersten Researcher- oder Planner-Start. Im reproduzierten Fall entstehen
Tests und Lock, kein Builder-Aufruf. Strategiequelle, Aufwand und Workflow
stimmen in Checkpoint, Events und `PipelineResult` überein. Deterministische
Preflight-Abbrüche verbrauchen weiter keine Agenten-Turns.

### A3 · Testfehler von Fehlern bei der Ausführung trennen

**Befund.** Der Tester-Agent war erfolgreich. Für den nachgelagerten
Testbefehl wurde ein Timeout mit Rückgabecode 124 simuliert. `test-only`
endete trotzdem mit Exit 0 und fünf Artefakten.

- [ ] In `tests/test_pipeline_stages.py` den Testbefehl nach erfolgreichem
  Tester separat steuern. Beide Strategien `test-only` und `implement`
  für Timeout, fehlende Binary, Prozessabbruch und regulären Testfehler prüfen.
- [ ] In `orchestrator/sandbox.py` die Ursache eines Ausführungsfehlers
  explizit erhalten. Durch `orchestrator/target_contract.py` bis zur
  Tester-Stufe reichen. Vorhandene Aufrufer bei Gate und Baseline mitprüfen.
  Ein vom Werkzeug selbst gelieferter Code 124 oder 127 kann bei einem
  eigenen Testvertrag eine andere Bedeutung haben. Weder Ausgabetext noch
  Zahl allein reichen zur Unterscheidung.
- [ ] Die RED-Entscheidung zentral im Testvertrag treffen und in
  `orchestrator/stages_plan.py` aufrufen. Die bestehende Ausschlussliste
  `tester_red_exit_codes` beibehalten. Python-Standard für 0, 1, 2 und 5
  sowie eigene Verträge in `tests/test_target_contract.py` absichern.
  Der dokumentierte Collection-Fehler bei noch fehlender Implementierung
  bleibt als RED zulässig. Exit 5 darf kein pytest-Gate bestehen.

**Abnahme.** Ein Fehler der Ausführung führt zu Exit 1 und einer eindeutigen
Diagnose. Es gibt weder einen Builder-Start noch einen erfolgreichen
Testoutput. Ein regulärer fehlschlagender Test erlaubt weiterhin den
vorgesehenen nächsten Schritt.

### A4 · Abschluss, Freigabe und Übernahme getrennt bewerten

**Befund.** Erfolgreiche `test-only`- und `research-only`-Läufe mit regulärer
Triage lieferten Artefakte. Die CLI bot Apply an. Die Monitor-Zusammenfassung
wertete `outcome="run"` als Fehlschlag. Die bisherigen positiven Monitor-Tests
lassen genau dieses Triage-Event aus.

| Fall | CLI-Exit | Freigabe | Erwartete Aussage |
|---|---:|---|---|
| Output vollständig, Triage `run` | 0 | Nein | Ergebnis vorhanden, kein Apply-Hinweis |
| Output nach Fehler | 1 | Nein | Fehlergrund sichtbar |
| Abgebrochener Prozess | prozessabhängig | Nein | Abbruch sichtbar |
| Gate und Review bestanden, Siegel fehlt | 1 | Nein | Versiegelung fehlgeschlagen |
| Versiegelt, Review `needs_human` | 1 | Ausstehend | Auf Entscheidung warten |
| Versiegelt und freigegeben, kein Apply angefordert | 0 | Ja | Übernahme möglich, sofern Arbeitsstand erhalten |
| Angefordertes Apply fehlgeschlagen | 1 | Prüfurteil bleibt erhalten | Übernahme fehlgeschlagen |
| Apply erfolgreich | 0 | Ja | Übernahme erfolgt |
| Expliziter Output-Hinweis mit `--apply` | 2 | Nein | Vertragsfehler vor dem Start |

- [ ] In `tests/test_monitor_triage.py` und `tests/test_orchestrator.py`
  dieselben realistischen Ereignisfolgen für Erfolg und Fehler nutzen.
  `triage.decided` mit `run`, `task.completed` mit Artefakten und die
  Gegenprobe mit abgebrochenem Planner oder Tester einschließen.
- [ ] In `orchestrator/pipeline_types.py`, `pipeline.py` und `main.py`
  die CLI-Freigabe vom Exit-Code entkoppeln. Für Output-Strategien weder
  Apply noch Dry-Run empfehlen. Nach `--cleanup` keine Befehle mit bereits
  entfernten Pfaden ausgeben. Die vorhandenen Felder für Klassifikation,
  Aufwand und Architektur aus der gespeicherten Entscheidung befüllen.
- [ ] Eine reine Entscheidungsfunktion für die gemeinsamen Regeln verwenden.
  CLI und Monitor übergeben jeweils die ihnen vorliegenden Fakten.
  `monitor/projection.py`, `status.py`, `flow_build.py` und `render.py`
  auf dieselben Regeln umstellen. `run` ist eine reguläre Triage-Entscheidung.
  Ein abgeschlossenes Event allein beweist keinen erfolgreichen Output.
  Die publizierten Artefakte je Strategie, Fehler und Abbrüche berücksichtigen.
- [ ] Ältere Historien ohne Triage-Event oder Artefaktliste separat testen.
  Fehlende Nachweise dürfen keine Freigabe erzeugen. Das ursprüngliche
  CLI-Ergebnis bleibt nach späterer menschlicher Entscheidung unverändert.
  Der Monitor darf eine passende Genehmigung aus den Events berücksichtigen.

**Abnahme.** Die Tabelle ist als parametrisierter Test ausführbar. Liste und
Detailansicht stimmen überein. Das aktuelle Event `task.completed` belegt kein erfolgreiches
Apply. Der Monitor leitet es weder aus dem Siegel noch aus dem Review ab.
Die CLI meldet den lokalen Apply-Ausgang aus dem tatsächlichen Ergebnis.

### A5 · Gesamtabnahme gegen echte Ereignisfolgen

- [ ] Die fünf ausführbaren Strategien mit allen drei Recherchemodi als
  schnelle Tests prüfen. Ergänzend deterministische Ablehnung, Eskalation,
  ungültige Klassifikation, fehlendes Review und Apply-Konflikt abdecken.
- [ ] Mit `nats_url` und Fake-Agenten mindestens die beiden Output-Strategien,
  automatische Auswahl bei erzwungener Recherche, einen versiegelten
  Implementierungslauf und einen fehlgeschlagenen Testprozess ausführen.
  Die aufgezeichneten Events direkt an die Monitor-Projektion übergeben.
  Mit `create_app(index=...)` Liste und Detailansicht im Testprozess prüfen.
- [ ] Für CLI, Worker und Monitor-Subprozess denselben `RunSpec` durch
  die echten Argumentparser führen. In `tests/test_run_spec.py` und
  `tests/test_agent_effort.py` Strategie, Recherchemodus und Budgets vergleichen.
- [ ] README, `docs/MONITOR.md` und `docs/TARGET-CONTRACT.md` mit der
  Ergebnismatrix abgleichen. Pro Fehler den vor der Änderung fehlschlagenden
  Test und nach der Änderung die Prüfergebnisse dokumentieren.

## B · Wartbarkeit und Testtiefe

- [ ] **B1 · 3–5 PT.** Die Auswahl der nächsten Stufe aus Strategie,
  Checkpoint und Recherchebedarf als reine Funktion extrahieren. Den
  Katalog als einzige Quelle der Reihenfolge beibehalten. Vorher und
  nachher dieselben Übergänge und Resume-Fälle aus A vergleichen.
- [ ] **B2 · 2–4 PT.** Die realen Einstiegspunkte von Builder, Tester,
  Verifier und CLI mit Fake-SDK und echten Parsern prüfen. Erfolg, Timeout,
  fehlendes Ergebnis und Prozessfehler einbeziehen. Ausgangsabdeckung
  rund 48 %, 53 %, 63 % und 56 %. Als erstes Ziel je 70 % anstreben.
  Modulgrenzen erst nach stabilen Messungen in `scripts/check_ratchets.py`
  ergänzen. Bestehende Mindestwerte erhalten.
- [ ] **B3 · 3–5 PT.** Doppelte Fortschritts- und Statusberechnungen aus
  Listen- und Detailansicht zusammenführen. Darstellungslogik getrennt
  halten. Dieselben Ereignisse vor und nach Cache-Verdrängung, Replay und
  Wiederverbindung vergleichen. Die HTMX-Tests müssen weiterhin genau
  ein Wurzelelement je Polling-Fragment nachweisen.

**Abnahme.** Alle Fälle aus A bleiben grün. Unveränderte Historien ergeben
auch nach Replay dieselben fachlichen Entscheidungen. Die Größenlimits von
900 Zeilen je Modul und 180 je Funktion bleiben eingehalten.

## C · Fachliche Qualität unabhängig prüfen

- [ ] **Pilot.** Zehn versionierte Aufgaben mit festem Ausgangsstand,
  erwarteter Strategie, Akzeptanzkriterien und unabhängigen Prüfungen
  vorbereiten. Eine Beispielaufgabe verlangt eine Suche, die Groß- und Kleinschreibung ignoriert.
  Eine Lösung, die nur exakte Treffer findet, muss bei der Abnahme scheitern,
  selbst wenn die erzeugten Tests grün sind.
- [ ] Die unabhängigen Prüfungen erst nach Abschluss außerhalb des
  Agenten-Worktrees anwenden. Für Testsätze bekannte fehlerhafte und korrekte
  Varianten verwenden. Recherchepläne anhand vorab definierter Kriterien
  bewerten. Zuerst mit bekannten guten und mangelhaften Ergebnissen prüfen,
  ob das Verfahren beide zuverlässig unterscheidet.
- [ ] **Vergleich.** Auf 30–50 Aufgaben ausbauen. Profile mit denselben
  Aufgaben, Ausgangsständen und Budgets vergleichen. Bei mehreren Durchläufen
  die Streuung je Aufgabe ausweisen. Reale Modellläufe getrennt von der
  Standard-CI mit vorab festgelegtem Kostenlimit einplanen.
- [ ] **Bericht.** Je Strategie Anzahl, korrekte Klassifikation, Erfolg
  vor und nach Reparatur, fachliche Abnahme, Nacharbeit, Dauer und Kosten
  ausweisen. Falschfreigaben als fachlich gescheiterte freigegebene Änderungen
  geteilt durch alle fachlich geprüften Freigaben angeben. Ausfälle und
  unbekannte Kosten separat ausweisen. Jede Falschfreigabe untersuchen und
  als reproduzierbaren Fall in den Katalog übernehmen.

**Abnahme.** Der Pilot lässt sich mit identischen Eingaben wiederholen.
Ein Ergebnisbericht enthält Zähler, Nenner, verwendete Profile und Grenzen
der Aussagekraft. Erst auf dieser Grundlage Modellprofile bewerten.

## Prüfung, Einführung und Rückweg

Für A und B nach jedem Paket gezielt die betroffenen Tests ausführen.
Vor der jeweiligen Gesamtabnahme die Projektprüfungen einschließlich der
isolierten NATS-Suite und der CI-Grenzwerte laufen lassen.

```bash
mise run lint
mise run typecheck
mise run test
mise run test:integration
mise exec -- python -m pytest tests/ -q -m "not integration" --cov --cov-report=json:coverage.json
mise exec -- python scripts/check_ratchets.py --coverage coverage.json
git status --short --branch
```

Keine neuen Strategien, Agentenrollen, Eventtypen, Startwege oder UI-Funktionen
einführen. Bestehende Historien, Receipts und Checkpoints unverändert lassen.
Bei einer Regression das betroffene Paket isoliert zurücknehmen, den Test
behalten und betroffene Läufe vor einer Übernahme neu prüfen. Weder alte
Events umschreiben noch fehlende Siegel nachträglich konstruieren.

Der Betriebsrahmen bleibt der [lokale Einzelplatzbetrieb](../../THREAT-MODEL.md).
Für einen späteren Ausbau zuerst Betriebsziel, gleichzeitige Schreiber,
Aufbewahrungsbedarf und Ressourcenbudget festlegen. Dazu die vorhandene
[Lastmatrix](../../OPERATIONS.md#reproduzierbarer-lasttest) mit repräsentativen
Ereignisgrößen wiederholen und die Grenzen für Kaltstart und Speicher messen.
Ein Mehrbenutzerbetrieb erfordert eine eigene Bewertung.
