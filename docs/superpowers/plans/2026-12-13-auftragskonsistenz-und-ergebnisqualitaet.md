# NATSForge · Aufträge verlässlich fortsetzen und Ergebnisse prüfen

**Stand 13.12.2026 · Ausgangspunkt `0a3ac11` · Status geplant**

Dieser Folgeplan übernimmt die acht Prioritäten aus Abschnitt 7 der Neubewertung
nach dem [Stabilisierungsplan](2026-12-13-pipeline-stabilisierung.md).
Für den lokalen Betrieb mit einem Operator gilt als erstes Ziel, dass ein
Neustart denselben Auftrag mit denselben Vorgaben fortsetzt und sein Ergebnis
in Checkpoint, CLI und JetStream nachvollziehbar bleibt.

## Reihenfolge und Aufwand

| Paket | Liefergegenstand | Voraussetzung | Personentage |
|---|---|---|---:|
| [P0.1](#p01) | Unveränderliche Auftragsidentität bei Resume | sofort | 2–4 |
| [P0.2](#p02) | pytest-Fehlerklassen korrekt unterscheiden | parallel zu P0.1 | 1–2 |
| [P0.3](#p03) | Konsistenter Abschluss zwischen Checkpoint und JetStream | Zustandsformat aus P0.1 | 2–4 |
| [P1.1](#p11) | Gespeicherte Output-Artefakte erneut validieren | P0.1 und P0.3 | 1–2 |
| [P1.2](#p12) | Triage-Eskalation und Bedienhinweise vereinheitlichen | Abschlussregeln aus P0.3 | 1–2 |
| [P1.3](#p13) | Fachliche Akzeptanzprüfungen vertiefen | offline sofort möglich | 3–6 |
| [P1.4](#p14) | Reale Modellvergleichsläufe auswerten | P0, P1.1–P1.3, separates Budget und GO | 3–5 |
| [P2.1](#p21) | Aufbewahrung und Betriebsverhalten untersuchen | P0.3 und P1.1, eigener Testserver | 3–6 |

**Gesamt 16–31 Personentage** einschließlich Tests und Dokumentation.
Davon entfallen 5–10 auf P0, 8–15 auf P1 und 3–6 auf P2. Modelllaufzeit,
Anbieterkosten und Wartezeiten kommen hinzu. Parallelisierung verkürzt
gegebenenfalls die Kalenderzeit. Die Schätzung setzt die vorhandenen
Startwege, Strategien und Eventtypen voraus.

1. **Meilenstein A nach 5–10 Personentagen.** P0 gemeinsam mit echten
   Prozessabbrüchen an den Übergängen und isoliertem JetStream abnehmen.
2. **Meilenstein B nach insgesamt 10–20 Personentagen.** P1.1–P1.3 liefern
   überprüfbare Ausgaben, eindeutige Bedienhinweise und einen getesteten
   Aufgabenkatalog. Diese Version kann ohne Modellkosten abgenommen werden.
3. **Meilenstein C.** Den Modellvergleich und die Betriebsanalyse getrennt
   auswerten. P2.1 kann während der Wartezeit auf P1.4 laufen. Beide enden
   mit einer begründeten Empfehlung und den Grenzen der Messung.

Jedes Paket beginnt mit dem kleinsten Test für den beschriebenen Befund
oder mit einem vorab festgelegten Messprotokoll. Die Reproduktionen aus der
Neubewertung als dauerhafte Tests übernehmen. Jedes Paket separat prüfen.
P0.1 und P0.3 ändern beide `pipeline_state.py` und sollten nacheinander
integriert werden.

<a id="p01"></a>
## P0.1 · Unveränderliche Auftragsidentität bei Resume

**Befund.** Nach dem Tester-Checkpoint wurde das Ticket am selben Pfad von
Addition auf Multiplikation geändert. Beim Neustart ohne das ursprüngliche
`--max-turns 80` erhielt der Builder den neuen Auftrag, den alten Plan und
12 Turns. Der Lauf mit Testagenten endete erfolgreich.

- [ ] In `tests/test_pipeline_resume.py` unmittelbar vor `_build_gate()`
  abbrechen. Ticketänderung, weggelassene Option, identische Wiederholung
  und explizit abweichendes Budget in getrennten Tests prüfen. Die tatsächlich
  übergebenen Argumente mit den Rollenparsern aus `tests/test_agent_effort.py`
  prüfen.
- [ ] In `orchestrator/run_spec.py`, `pipeline_setup.py` und `pipeline_state.py`
  einen versionierten Auftragsdatensatz definieren. Vor dem ersten Agenten
  Ticketinhalt und SHA-256, Zielrepository, Basis-Commit, aufgelösten
  Testvertrag, Strategiehinweis, Katalogversion, Recherche-, Review- und
  Reparaturvorgaben festhalten. Alle Rollen lesen dieselbe Ticketkopie.
  Zugangsdaten und komplette Umgebungen bleiben außen vor.
- [ ] In `stages_triage.py` die Klassifikation mit wirksamer Strategie,
  Recherchepflicht, Modell und Effort je Rolle sowie Turn-, Zeit- und
  Reparaturbudgets atomar speichern. Die Entscheidungen vor der Triage
  ebenfalls reproduzierbar halten. `pipeline.py` und die Stufen beziehen
  ihre Parameter beim Resume aus diesem Stand.
- [ ] Beim Abschluss jeder Stufe die benötigten Dateien mit Prüfsumme binden,
  etwa Triage, Architektur, Recherche, Plan, Tester-Lock und Refactor-Baseline.
  In `_resume_worktree()` vor dem nächsten Agenten oder Apply die für
  diese Stufe erwarteten Eingaben, Dateien, Historie und Siegel prüfen.
  Ausgelassene Optionen übernehmen den gespeicherten Wert. Widersprüche
  führen zu einer Diagnose mit Feldname und Hinweis auf eine neue Task-ID.
- [ ] In `tests/test_run_spec.py` die drei Startwege abgleichen. Reine
  Laufzeitoptionen wie Logging und Cleanup getrennt behandeln. Die
  Apply-Absicht darf ein Resume nicht stillschweigend erweitern. Der
  bestehende separate Apply eines gültigen Receipts bleibt möglich.

**Abnahme.** Unterbrechungen nach Triage, Recherche, Plan, Test, Review,
`sealed` und `done` ergeben bei gleichen Eingaben dieselben wirksamen
Parameter. Im Beispiel bleiben es 80 Turns. Geänderte Eingaben oder fehlende
Nachweise stoppen vor einer weiteren Aktion. Der ursprüngliche Checkpoint,
seine Historie und sein Receipt bleiben erhalten, auch mit `--cleanup`.

<a id="p02"></a>
## P0.2 · pytest-Fehlerklassen korrekt unterscheiden

**Befund.** Ein ungültiges `addopts = --unknown-project-setting` in
`pytest.ini` ergab Exit 4. Trotzdem meldete `test-only` Erfolg und fünf
Artefakte. Der Python-Standard schließt bisher nur 0 und 5 als RED aus.

- [ ] Den Fall mit echtem pytest in einem temporären Zielprojekt für
  `test-only` und `implement` reproduzieren. In `tests/test_target_contract.py`
  und `tests/test_pipeline_stages.py` die folgende Entscheidungstabelle für
  den eingebauten Python-Vertrag festschreiben.

| Befund des Testprozesses | RED nach dem Tester |
|---|---|
| 0, Tests grün | Nein |
| 1, belegter fehlgeschlagener Test | Ja |
| 2, beim Sammeln fehlt nachweislich die im neuen Test erwartete Implementierung | Ja |
| 2, Abbruch, anderer oder unklarer Sammelfehler | Nein |
| 3, interner Fehler oder 4, fehlerhafter Aufruf | Nein |
| 5, keine Tests, oder unbekannter Code | Nein |
| Startfehler, Timeout oder Signal | Nein, eigene Ausführungsdiagnose |

- [ ] Die Entscheidung in `orchestrator/target_contract.py` zentralisieren.
  `sandbox.py` liefert den Prozessstatus. Für den Standardlauf über einen
  pytest-Hook strukturierte Befunde pro Aufruf erfassen. Alte Befunde,
  ein bloßer Exit 2 oder eine Textzeile reichen nicht aus. Fehlende
  Nachweise führen zu einer verständlichen Ablehnung. Den unterstützten
  Containerpfad mitprüfen.
- [ ] In `stages_plan.py` die Diagnose vor dem Lock ausgeben. Bei Ablehnung
  weder Tests als Ergebnis ausliefern noch den Builder starten. Für eigene
  Kommandos die Ausschlussliste `tester_red_exit_codes` und regulär
  zurückgegebene Codes wie 124 und 127 erhalten.
- [ ] In `tests/test_gate.py` und `tests/test_pipeline_projection.py` Gate,
  Refactor-Baseline, CLI und Monitor gegenprüfen. Die Beispiele und die
  Sonderregel für Sammlung in [Testvertrag](../../TARGET-CONTRACT.md)
  aktualisieren.

**Abnahme.** Der reproduzierte Konfigurationsfehler ergibt Pipeline-Exit 1
mit Diagnose und ohne Lieferung. Ein echter fehlgeschlagener Test und der
belegte Fall einer fehlenden Implementierung erlauben weiterhin den
vorgesehenen Ablauf. pytest-Exit 5 besteht weder Gate noch Baseline.

<a id="p03"></a>
## P0.3 · Konsistenter Abschluss zwischen Checkpoint und JetStream

**Befund.** Ein Abbruch bei `research-only` nach `_advance("done")` und vor
`_publish_completed()` hinterließ beim Resume Exit 0 ohne
`factory.task.completed`. Der Monitor zeigte weiterhin `queued`.

- [ ] In `tests/test_pipeline_resume.py` und `tests/test_pipeline_projection.py`
  die unten genannten Abbruchpunkte zunächst mit einem simulierten Transport
  und dann mit `nats_url` prüfen. Einen echten Kindprozess beenden und
  denselben Auftrag in einem neuen Prozess fortsetzen.
- [ ] In `pipeline_state.py` den Abschlussversuch getrennt von der letzten
  fachlichen Stufe speichern. Vor dem Senden das vollständige bestehende
  Completion-Event einschließlich `eventId`, Zeit und Ergebnis atomar
  als ausstehend sichern. Nach Bestätigung die Zustellung dauerhaft
  vermerken. Nur fachlich endgültige Läufe auf `done` setzen.
- [ ] In `pipeline.py`, `stages_review.py` und `stages_triage.py` reguläre
  Ergebnisse, Preflight, Eskalation, wiederaufnehmbare Fehler und Exceptions
  über denselben Abschlussweg führen. Ein Transportfehler lässt die
  Zustellung offen. Den Fehlerpfad vor einem zweiten, widersprechenden
  Abschluss schützen. Cleanup bis zur Klärung zurückstellen.
- [ ] In `nats_client.py` beim Resume die Task-Historie nach der gespeicherten
  Event-ID und dem zugehörigen Inhalt prüfen. Frühere Versuche derselben
  Task getrennt halten. Für Wiederholungen dieselbe ID als `Nats-Msg-Id`
  verwenden. Die Korrektheit auch nach Ablauf des Deduplizierungsfensters
  testen. In der Projektion identische IDs nur einmal werten.

| Unterbrechung | Erwartetes Verhalten beim Neustart |
|---|---|
| Abschluss gespeichert, Senden noch nicht begonnen | Originalevent bei vollständiger Historie nachliefern |
| Server hat gespeichert, Bestätigung fehlt oder wurde lokal noch nicht gesichert | Vorhandenen Abschluss erkennen und lokal bestätigen |
| Bestätigung dauerhaft gespeichert | Ergebnis wiedergeben, keine erneute Zustellung |
| Herkunft fehlt, Historie unvollständig oder Inhalt widerspricht der ID | Automatik stoppen, Diagnose und Daten für Klärung erhalten |
| Apply möglicherweise erfolgt, lokaler Nachweis fehlt | Zielstand und Receipt abgleichen, bei Unklarheit ohne Kopieren stoppen |

**Abnahme.** Für Preflight, Triage, Output, Merge, Ablehnung und Apply-Fehler
stimmen ursprüngliches Ergebnis, Resume und Monitor nach Replay überein.
Pro Abschlussversuch zählt genau ein logisches Ergebnis. Die Wiederholung
der Zustellung startet keine Agenten, versiegelt nichts erneut und führt
kein zweites Apply aus. Ein Completion-Event allein belegt kein Apply.
Bei offener Zustellung meldet die CLI keinen Erfolg.

<a id="p11"></a>
## P1.1 · Gespeicherte Output-Artefakte erneut validieren

**Befund.** Nachdem `plan.md` eines abgeschlossenen `research-only`-Laufs
verschoben worden war, listete Resume die Datei weiter als Ergebnis und
endete mit Exit 0.

- [ ] In `tests/test_pipeline_resume.py` für beide Output-Strategien jeweils
  eine Datei entfernen, verändern, unlesbar machen und den Pfad vertauschen.
  Unveränderte Ausgaben als Positivkontrolle verwenden.
- [ ] In `stages_plan.py` und `pipeline_setup.py` dieselbe Pfad- und
  Hashlogik für Erfassung und erneute Prüfung verwenden. Bei `research-only`
  Recherche und Plan im zugehörigen Metadatenverzeichnis prüfen. Bei
  `test-only` die relativen Testdateien im Worktree mit dem Lock und dessen
  eigener Prüfsumme abgleichen. Textnormalisierung und Dateidigest je
  Artefaktart konsistent halten.
- [ ] Vor Erfolgsmeldung oder Nachlieferung eines erfolgreichen Outputs
  die Dateien prüfen. Fehlende Dateien einzeln benennen. Historische
  Events und Prüfsummen erhalten. Die lokale Prüfung gehört in den
  Orchestrator. `outcome.py` und der Monitor werten weiter die Evidenz aus.
- [ ] In [Betrieb](../../OPERATIONS.md) die Sicherung vor `--cleanup`
  und den Unterschied zwischen historischer Lieferung und aktueller
  lokaler Verfügbarkeit erklären.

**Abnahme.** Intakte Ergebnisse bleiben reproduzierbar. Bei Abweichung
meldet Resume einen Fehler mit betroffener Datei. Nach absichtlichem Cleanup
gibt es keine Zusage lokaler Verfügbarkeit. Ein Replay zeigt den belegten
historischen Stand ohne Dateizugriff.

<a id="p12"></a>
## P1.2 · Triage-Eskalation und Bedienhinweise vereinheitlichen

**Befund.** Mit `FAKE_TRIAGE_CONFIDENCE=low` entstand `ambiguous_ticket`.
Die CLI verwies auf eine Entscheidung im Monitor und meldete
`Merge allowed: pending`. Dort war der Lauf beendet und es gab kein Formular.

- [ ] In `tests/test_workflow_matrix.py`, `tests/test_monitor_triage.py`
  und `tests/test_monitor_human.py` dieselbe Ereigniskette über CLI,
  Task-Detail, Übersicht und Replay prüfen. Preflight-Ablehnung,
  unklare Triage, ungültige Klassifikation, Review und Erfolg abdecken.
- [ ] In `orchestrator/outcome.py` die Ursache der Eskalation auswerten.
  `main.py`, `monitor/status.py`, `dashboard.py` und `render.py` übernehmen
  diese Entscheidung. Bei unklarem Ticket auf Englisch zum Präzisieren
  und Neustarten mit neuer Task-ID auffordern. Keine Freigabe anbieten.
- [ ] Für ein versiegeltes Review mit `needs_human` die echte ausstehende
  Entscheidung erhalten. In `monitor/routes/decision.py` die Bindung an
  Review-ID und Changeset-Hash prüfen. Die bestehende Entscheidungsmatrix
  in [Monitor](../../MONITOR.md) und der [README](../../../README.md)
  abgleichen.

**Abnahme.** Eine Triage-Eskalation endet mit Exit 1, ohne Merge und ohne
Verweis auf eine unmögliche Entscheidung. Ausschließlich ein entscheidbares
Review zeigt das Formular. Die HTMX-Partials behalten beim wiederholten
Abruf genau ein passendes Wurzelelement.

<a id="p13"></a>
## P1.3 · Fachliche Akzeptanzprüfungen vertiefen

**Befund.** Bei `search-v1` bestand die fehlerhafte Lösung
`query.lower() in s.casefold()` die Prüfung. Für `search(["SS"], "ß")`
wird `["SS"]` erwartet. Auch eine korrekte Lösung ohne die geforderten
Regressionstests wurde akzeptiert.

- [ ] Beide Fälle in `tests/test_quality_checks.py` festhalten. In
  `scripts/quality/catalog.py` jeder Ticketanforderung mindestens eine
  überprüfbare Bedingung zuordnen. Geänderte Kriterien neu versionieren.
  Alte Manifeste und Berichte bleiben ihrem ursprünglichen Stand zugeordnet.
- [ ] In `checks.py` und `_probe.py` die Fälle der folgenden Matrix ergänzen.
  Je Anforderung eine gezielt fehlerhafte Variante und eine korrekte Lösung
  prüfen. Soweit möglich unterschiedliche korrekte Lösungswege zulassen.

| Strategie | Zusätzlicher Nachweis |
|---|---|
| implement | Unicode in beiden Argumenten, leere Eingaben und Randwerte. Geforderte Tests müssen auf der Referenz bestehen und mindestens einen passenden Defekt erkennen. |
| test-only | Leere, übersprungene und stets fehlschlagende Tests ablehnen. Assertions von Import- und Ausführungsfehlern unterscheiden. |
| refactor | Verhalten über mehrere Eingabeklassen bewahren, tatsächliche Nutzung des Helpers und unveränderte Bestandstests prüfen. |
| docs | Korrekte Werte im richtigen Zusammenhang verlangen. Widersprüchliche Angaben trotz vorhandener Schlüsselwörter erkennen. |
| research-only | Empfehlung gegen Messwerte und Grenzwert prüfen. Gegenbeispiele mit vertauschten Quellen und unpassendem Rückweg aufnehmen. |

- [ ] In `report.py` und `tests/test_quality_report.py` verletzte Kriterien
  einzeln ausweisen. Unprüfbare Ergebnisse separat zählen. Die unabhängigen
  Prüfungen bleiben außerhalb des Agenten-Worktrees. Nur vertrauenswürdige
  Stände im lokalen Prüfprozess ausführen.
- [ ] Pilot zweimal ausführen und die JSON-Berichte vergleichen. Danach
  den vollständigen Katalog prüfen und [Ergebnisqualität](../../QUALITY.md)
  mit Version, Anzahl der Kontrollen und verbleibenden Lücken aktualisieren.

```bash
mise exec -- python -m scripts.quality controls
mise exec -- python -m scripts.quality controls --full
```

**Abnahme.** Für alle zehn Pilotaufgaben und alle 30 Aufgaben der Vollserie
bestehen sämtliche Positivkontrollen. Keine bekannte fehlerhafte Variante
wird angenommen. Die Pilotberichte sind bei gleicher Eingabe identisch.
Beide Fehler aus `search-v1` werden unabhängig voneinander erkannt.

<a id="p14"></a>
## P1.4 · Reale Modellvergleichsläufe auswerten

**Vorschlag für das Messprotokoll.** Zwei Profile auf denselben zehn
Pilotaufgaben ergeben 20 Läufe. Für die Vollserie ergeben 30 Aufgaben,
zwei Profile und drei Wiederholungen 180 Läufe. Pilotdaten sind nur bei
unveränderter Konfiguration und identischen Eingaben anrechenbar.

- [ ] Vorab Commit, Katalogversion, Aufgaben-Hashes, Modelle und Effort je
  Rolle, feste Budgets, Wiederholungsnummern und Reihenfolge protokollieren.
  Die Reihenfolge der Profile abwechseln. Pro Lauf eine frische Kopie und
  Task-ID verwenden. Profile und Schlüssel lokal halten.
- [ ] Vor dem ersten kostenpflichtigen Lauf ein separates Operator-GO
  mit Kostenobergrenze einholen und das Limit beim Anbieter absichern.
  Bei unbekannten Kosten oder ausgeschöpftem Budget stoppen. Für die
  Standard-CI bleibt das Modellbudget bei 0 USD.
- [ ] Nach [Vergleichsanleitung](../../QUALITY.md) Eingaben mit
  `mise exec -- python -m scripts.quality prepare` und einem neuen
  Zielverzeichnis erzeugen. Über die bestehende CLI mit `--strategy auto`
  und `--review-mode strict` arbeiten. Apply und Cleanup deaktiviert lassen.
  Geschützte Prüfkriterien und Manifeste bleiben beim Operator.
- [ ] Nach jedem Lauf den Zielstand, die geforderten Sidecars, die effektiven
  Budgets und das Resultat erfassen. Bei Ausfall `files: null` und die
  Ursache dokumentieren. Ungleiche Paare kennzeichnen und vor dem Vergleich
  klären. Ausfälle im Gesamtbericht erhalten.
- [ ] Die Laufdaten mit `mise exec -- python -m scripts.quality compare runs.json`
  auswerten. Nach dem Pilot Datenvollständigkeit, Kosten und Prüfbarkeit
  kontrollieren. Vollserie mit `prepare --full` nur bei gedecktem Budget
  und belastbaren Paaren beginnen.

**Abnahme.** Der Bericht nennt je Profil und Strategie fachliche Abnahmen,
Erst- und Enderfolge, Klassifikationsfehler, Reparaturen, Ausfälle, Laufzeit,
Streuung und Kosten. Jede Quote enthält Zähler und Nenner. Die
Falschfreigabequote teilt fachlich durchgefallene Freigaben durch alle
fachlich geprüften Freigaben. Bei Nenner null bleibt sie undefiniert.
Ungeprüfte Freigaben separat nennen. Jede Falschfreigabe erhält einen
minimierten Regressionstest für die nächste Katalogversion. Bei unzureichender
Datenlage die Profilentscheidung offenlassen.

<a id="p21"></a>
## P2.1 · Aufbewahrung und Betriebsverhalten untersuchen

**Ausgangslage.** Für `FACTORY` greift die zuerst erreichte Grenze von
500.000 Nachrichten, 2 GiB oder 30 Tagen. Der bisherige
[Lasttest](../../OPERATIONS.md#reproduzierbarer-lasttest) liefert einen
Vergleichswert für kleine synthetische Nachrichten.

- [ ] Vor der Messung Zielhardware, typische Tasks pro Tag, gewünschte
  Aufbewahrungszeit sowie akzeptable Grenzen für Kaltstart, Antwortzeit
  und Speicherbedarf dokumentieren. Referenzlauf mit `mise run bench:stream`
  ausschließlich auf dem isolierten Testserver durchführen.
- [ ] In `tests/bench_stream.py` kleine, typische und große Agentenausgaben
  sowie gemischte Aufgaben testen. In `tests/test_stream_performance.py`
  die drei Grenzen einzeln mit kleinen Testlimits auslösen. Laufende Tasks,
  offene Reviews und ausstehende Abschlusszustellungen einbeziehen.
- [ ] Für `monitor/cache.py`, `monitor/index.py` und
  `orchestrator/stream_reader.py` Kaltstart, warmen Abruf, Wiederverbindung,
  Nachlauf, p95-Antwortzeit, Spitzen-RAM und Speichervolumen messen.
  Die Projektion nach jeder Unterbrechung mit einem frischen Replay
  vergleichen. Fehlende Nachweise dürfen keine Freigabe erzeugen.
- [ ] Für jedes Lastprofil die Reichweite in Tagen aus Nachrichten und Bytes
  pro Tag sowie dem Alterslimit berechnen. Schwankungen und Reserve ausweisen.
  In [Betrieb](../../OPERATIONS.md) den zuerst erreichten Grenzwert,
  Warnzeichen, empfohlene Kapazität und Rückweg dokumentieren.

**Abnahme.** Messdaten, Umgebung und Wiederholungszahl sind nachvollziehbar.
Jedes Lastprofil erhält eine Bewertung gegen die vorab gesetzten Ziele.
Eine Änderung produktiver Limits ist ein eigener Betriebsentscheid.
Bereits entfernte Evidenz lässt sich durch höhere Limits nicht zurückholen.

## Einführung und gemeinsame Abnahme

- [ ] **Vor dem Wechsel** offene Tasks und Checkpoint-Versionen inventarisieren.
  Bestehende Läufe möglichst mit ihrer bisherigen Version abschließen.
  Unvollständig belegte Altstände zur Einsicht erhalten und für eine
  Fortsetzung eine neue Task-ID verlangen. Keine Prüfsummen rückwirkend
  aus möglicherweise geänderten Dateien erzeugen.
- [ ] **Beim Wechsel** CLI, Worker und Monitor gemeinsam aktualisieren.
  Je einen frischen und einen unterbrochenen Lauf über alle drei Startwege
  mit Testagenten prüfen. Für den Monitor die eingespeiste Test-App nutzen.
  Für Aufträge mit neuem Checkpoint-Format ältere Worker ausschließen.
- [ ] **Bei Rücknahme** neue Starts anhalten, offene Zustellungen prüfen,
  Checkpoints und Receipts erhalten. Alte Software nur mit kompatiblen
  Aufträgen betreiben. Unklare Apply-Zustände vor einem erneuten Lauf
  anhand von Zielstand und Receipt klären.
- [ ] **Je Meilenstein** Regressionen, Testprotokoll und offene Risiken
  dokumentieren. Die folgenden Prüfungen auf dem gemeinsamen Stand ausführen.
  Coverage-Dateien außerhalb des Repositorys ablegen.

```bash
mise run lint
mise run typecheck
mise run test
mise run test:integration
report_dir="$(mktemp -d)"
COVERAGE_FILE="$report_dir/.coverage" mise exec -- python -m pytest tests/ -q \
  -m "not integration" --cov --cov-report="json:$report_dir/coverage.json"
mise exec -- python scripts/check_ratchets.py --coverage "$report_dir/coverage.json"
git status --short --branch
```

Die Abnahme verlangt grüne Regressionen, mindestens 85 % Gesamtabdeckung
und die bestehenden Modul- und Größenlimits. Neue Strategien, Agentenrollen,
Eventtypen, Startwege oder UI-Funktionen sind nicht vorgesehen. Dieser Plan
erteilt keine Freigabe für Host-UI, Wave 5, kostenpflichtige Läufe oder
Änderungen an produktiven Streams.
