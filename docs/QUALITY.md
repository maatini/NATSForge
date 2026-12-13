# Ergebnisqualität unabhängig prüfen

Stand 13. Dezember 2026 · [Stabilisierungsplan](superpowers/plans/2026-12-13-pipeline-stabilisierung.md) · [Ergebnismatrix der CLI](../README.md#ergebnis-eines-laufs)

Ein bestandener Test mit `search(["Paris"], "Paris")` sagt wenig darüber aus, ob die Suche auch `"PARIS"` oder `"Straße"` findet. Die Aufgabe `search-v1` verlangt Unicode-Suche mit `casefold`, Teiltreffer, Reihenfolge und Duplikate. Die unabhängige Prüfung findet die fehlerhafte Lösung auch bei grünem Beispieltest.

## Pilot wiederholen

Diese Befehle brauchen weder Modellschlüssel noch JetStream. Die Ausgabe ist JSON. `controls` endet bei einer unerwarteten Bewertung mit einem Fehler.

```bash
mise exec -- python -m scripts.quality controls > pilot.json
mise exec -- python -m scripts.quality controls --full > vergleich.json
```

Der [versionierte Katalog](../scripts/quality/catalog.py) enthält je Strategie zwei Pilotaufgaben und insgesamt sechs Aufgaben. Jede Aufgabe hat ein festes Ticket, einen Ausgangsstand und vorab festgelegte Kriterien. Bei Änderungen an diesen Eingaben eine neue Versionskennung vergeben. Die [Kontrollen und Prüfungen](../scripts/quality/checks.py) liegen außerhalb der Zielprojekte.

| Strategie | Unabhängige Prüfung | Akzeptiert, Profil `positive` | Akzeptiert, Profil `negative` |
|---|---|---:|---:|
| implement | Funktionswerte, Randfälle und unveränderte Eingaben | 6/6 | 0/6 |
| test-only | Tests bestehen auf der korrekten Implementierung und erkennen zwei bekannte Fehler durch fehlgeschlagene Assertions | 6/6 | 0/6 |
| refactor | Verhalten, Helper-Aufrufe und unveränderte Bestandstests | 6/6 | 0/6 |
| docs | Ausschließlich README geändert, korrekter Standardwert, Befehl und Fehlertext | 6/6 | 0/6 |
| research-only | Messwerte und Quelle, Auswahl, Grenzwert, Rückweg, Planstruktur und unverändertes Projekt | 6/6 | 0/6 |

**Kontrollbericht.** Zwei Pilotläufe lieferten identische Berichte mit jeweils 10/10 angenommenen Positivkontrollen und 0/10 angenommenen Negativkontrollen. Der vollständige Lauf umfasste 60 Kontrollen. Die simulierten Profile setzen bei allen Aufgaben die richtige Klassifikation und einen erfolgreichen ersten Lauf voraus. Für die drei Merge-Strategien setzen sie eine Freigabe. Die Prüfung fand beim Profil `negative` 18/18 Falschfreigaben, bei `positive` 0/18. Für Output-Strategien ist diese Quote undefiniert. Kosten, Laufzeit und Reparaturzahl der simulierten Läufe stehen auf null. Die Daten messen die Trennschärfe dieser Prüfungen. Sie erlauben keine Rangfolge realer Modelle.

Die 18 absichtlich falschen Freigaben sind als reproduzierbare Varianten in `reference(case, good=False)` enthalten. Die sechs Implementierungen verfehlen jeweils Groß- und Kleinschreibung, Reihenfolge, Reststücke, leere Wörter, zyklische Verschiebung oder Vorrang bei Schlüsselkollisionen. Die sechs Refactorings definieren die Hilfsfunktion, nutzen sie aber nicht. Die sechs Dokumentationen nennen einen falschen Standardwert.

## Abgeschlossene Läufe vergleichen

1. Einen neuen Ordner außerhalb der Agenten-Worktrees vorbereiten. `--full` wählt 30 Aufgaben, ohne das Flag sind es zehn.

   ```bash
   mise exec -- python -m scripts.quality prepare --full /tmp/natsforge-aufgaben
   ```

2. Für jeden Lauf nur das jeweilige `ticket.md` und eine frische Kopie von `repo/` an die bestehende CLI übergeben. Die Datei `manifest.json` bleibt beim Operator. Sie enthält die SHA-256-Kennung aus Ticket und Ausgangsdateien sowie Strategie und Kriterien. `--strategy auto` verwenden. Den Worktree für die Auswertung erhalten.
3. **Modellläufe separat planen.** In der Standard-CI gilt ein Modellbudget von 0 USD. Vor einem realen Vergleich die Profilnamen inklusive Modellversion und Effort je Rolle, die Zahl der Wiederholungen und ein Kostenlimit für die gesamte Serie festlegen. Das Limit vor dem Start beim Anbieter absichern. Bei unbekannten Kosten die Serie anhalten. Der Auswerter startet keine Pipeline und erzwingt kein Anbieterlimit. Für einen gepaarten Vergleich dieselben Aufgaben und Wiederholungsnummern mit gleichen Turn-, Zeit- und Reparaturbudgets verwenden. Unterschiedliche effektive Budgets im Checkpoint vor der Auswertung klären.
4. Erst nach Laufende ein JSON-Array mit je einem Eintrag pro Lauf erstellen. `files` enthält den vollständigen Zielstand als Text nach relativen Pfaden, ohne Git-Metadaten oder Caches. Für `research-only` die beiden Sidecars `plan.md` und `research.md` ergänzen. Für `test-only` wird wie im Ticket ein `unittest.TestCase` in `tests/test_solution.py` erwartet. Bei fehlendem Ergebnis `files` auf `null` setzen und den Ausfall unter `failure` nennen. Für einen vorhandenen, aber leeren Stand `{}` verwenden.

   Beispiel einer absichtlich fehlerhaften Lösung für die Suche mit einem zu schwachen eigenen Test

   ```json
   [{
     "case": "search-v1",
     "input_sha256": "0691d5ed84d081c863acf3a9f841107e921a9f08b40724047da50f1595435376",
     "profile": "example",
     "repeat": 1,
     "budget": {"turns": 40, "timeout": 600, "repairs": 2},
     "classified": "implement",
     "successful": true,
     "repairs": 0,
     "approved": true,
     "seconds": 15,
     "cost_usd": null,
     "failure": null,
     "files": {
       "solution.py": "def search(items, query):\n    return [s for s in items if query in s]\n",
       "tests/test_solution.py": "from solution import search\ndef test_exact():\n    assert search(['Paris'], 'Paris') == ['Paris']\n"
     }
   }]
   ```

5. Nur vertrauenswürdige lokale Ergebnisse auswerten. Die Python-Prüfungen führen eingereichten Code in frischen temporären Verzeichnissen mit separatem Interpreter, leerer Umgebung und Zeitlimit aus. Die Prozesse haben weiterhin die Rechte des lokalen Benutzers. Für fremden Code ist eine zusätzliche Betriebssystem-Isolation erforderlich.

   ```bash
   mise exec -- python -m scripts.quality compare runs.json > bericht.json
   ```

`classified` entspricht dem erkannten Arbeitsauftrag, bei fehlender Klassifikation `null`. `successful` bezeichnet den ursprünglichen Erfolg des Laufs, `approved` die Freigabe des geprüften Stands. Die Angaben zu Herkunft, Status, Kosten und Budget stammen vom Operator. Der Vergleich prüft die Kennung gegen den Katalog und lehnt doppelte oder ungleich gepaarte Daten ab.

## Bericht lesen

`profiles` gruppiert nach Profil und erwarteter Strategie. `by_case` zeigt die Streuung je Aufgabe mit Minimum und Maximum der Laufzeit sowie Populationsstandardabweichungen für Laufzeit und fachliche Abnahme. Quoten haben die Form `[Zähler, Nenner]`. Ein Nenner von null bedeutet, dass es keine Beobachtungen gibt.

- `first_pass` zählt Erfolge ohne Reparatur. `final_pass` zählt alle Erfolge einschließlich reparierter Läufe. `rework` erfasst Läufe mit Reparaturen und `repair_count` die Zahl der Reparaturrunden.
- `acceptance` bezieht sich auf fachlich geprüfte Stände. `false_approvals` zählt fachlich gescheiterte Freigaben unter allen geprüften Freigaben. Fehlende Stände werden bei `unchecked_approvals` ausgewiesen.
- `failures` zählt gemeldete Ausfälle. `cost_usd` summiert bekannte Kosten und `unknown_costs` zählt fehlende Beträge.
- Für jede Falschfreigabe nennt die Liste `false_approvals` auf oberster Ebene Aufgabe, Profil, Wiederholung und verletzte Kriterien. Den betroffenen Stand zusammen mit der Eingabe lokal sichern, die Ursache isolieren und eine minimierte fehlerhafte Variante mit passender Positivkontrolle in den Katalog aufnehmen. Die fachliche Prüfung ändert keine Events, Receipts oder Freigaben.

## Abnahme der Stabilisierung

| Fehler vor der Änderung | Regressionstest | Geprüftes Verhalten |
|---|---|---|
| Fehlende Herkunft, Gate-ID oder Review-ID ließen Exit 0 zu | `test_missing_evidence_stops_before_apply_and_denies_merge` | Exit 1, keine Freigabe, kein Apply. Ein Receipt ohne erhaltenes Siegel blockiert Resume. |
| Erzwungene Recherche übersprang die Triage | `test_forced_research_respects_auto_triage` | Beide Aufrufformen führen nach der Triage zu Tests und Lock ohne Builder. |
| Timeout, fehlendes Programm und Signalabbruch galten als RED | `test_tester_command_must_confirm_red` | Beide betroffenen Strategien brechen vor dem Builder ab. Ein regulärer Testfehler bleibt zulässig. |
| CLI bot Apply für Output an, Monitor bewertete die normale Triage als Fehler | `test_output_cli_requires_deliverables_and_never_advertises_apply`, `test_output_evidence_in_list_and_detail` | Vollständiger Output ohne Freigabe. Abbruch, fehlende Artefakte und fehlendes Siegel verhindern Erfolg. |

Die [Stufenmatrix](../tests/test_workflow_matrix.py) prüft alle fünf ausführbaren Strategien, alle Recherchemodi und Wiederaufnahme. Die [Integrationsprüfung](../tests/test_pipeline_projection.py) gibt aufgezeichnete JetStream-Events an Liste und Detailansicht weiter. Bei der Wiederaufnahme bleiben veröffentlichte Siegel an ihre ursprünglichen Gate- und Review-IDs gebunden. Ein fehlendes Siegel wird nicht nachgebaut. Für eine erneute Prüfung mit unvollständiger Historie einen neuen Lauf anlegen.

**Prüfstand vom 13. Dezember 2026.** Auf macOS mit Python 3.11.18 bestanden 1.179 schnelle Tests und 100 Integrationstests mit isoliertem JetStream. Die schnelle Suite erreichte 89,82 % Zeilenabdeckung. Builder, Tester, Verifier und CLI erreichten 95,2 %, 95,3 %, 93,7 % und 96,4 %. Für jeden dieser vier Einstiegspunkte gilt jetzt ein Mindestwert von 70 %. Ruff, mypy und alle Größen- und Coverage-Grenzen bestanden. Der Pilotbericht hatte bei beiden Durchläufen die SHA-256-Prüfsumme `39c05fd27892fe998b07213cc63d2932220868434c9ec7ebd1f060c58d150e74`.
