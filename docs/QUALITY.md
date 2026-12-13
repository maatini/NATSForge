# Ergebnisqualität unabhängig prüfen

Stand 13. Dezember 2026 · [Abnahme der Auftragskonsistenz](#abnahme-der-auftragskonsistenz-vom-13-dezember-2026) · [Ergebnismatrix der CLI](../README.md#ergebnis-eines-laufs)

Bei `search(["SS"], "ß")` ist `["SS"]` der erwartete Treffer. Die frühere Prüfung akzeptierte `query.lower() in s.casefold()`. Der [Qualitätskatalog v3](../scripts/quality/catalog.py) prüft beide Argumente mit Unicode-Beispielen. Eine korrekte Suche ohne die geforderten Regressionstests scheitert unabhängig davon an den beiden Testkriterien.

## Pilot wiederholen

Diese Befehle arbeiten offline ohne Modellschlüssel und JetStream. Die [synthetischen Varianten](../scripts/quality/examples.py) und [fachlichen Prüfungen](../scripts/quality/checks.py) bleiben außerhalb der Zielprojekte. Bei einer falschen Bewertung, einem nicht prüfbaren Ergebnis oder einem verfehlten Zielkriterium beendet sich `controls` mit einem Fehler.

```bash
report_dir="$(mktemp -d)"
mise exec -- python -m scripts.quality controls > "$report_dir/pilot.json"
mise exec -- python -m scripts.quality controls > "$report_dir/pilot2.json"
cmp "$report_dir/pilot.json" "$report_dir/pilot2.json"
mise exec -- python -m scripts.quality controls --full > "$report_dir/full.json"
mise exec -- python -m scripts.quality controls --full > "$report_dir/full2.json"
cmp "$report_dir/full.json" "$report_dir/full2.json"
shasum -a 256 "$report_dir"/*.json
```

Der Pilot enthält zwei Aufgaben je Strategie, die Vollserie sechs. Jede Aufgabe hat ein festes Ticket, einen Ausgangsstand und ein Prüfkriterium je Anforderungsgruppe. Für jedes Kriterium gibt es mindestens eine gezielt fehlerhafte Variante. Die Spalten zeigen die fachlich angenommenen Stände im vollständigen Katalog.

| Strategie | Unabhängige Prüfung | Positivkontrollen | Negativkontrollen |
|---|---|---:|---:|
| implement | Unicode, Reihenfolge, leere Eingaben, Grenzen und unveränderte Argumente. Die Tests bestehen auf Referenz und Einreichung und erkennen mindestens eine passende fehlerhafte Variante durch eine Assertion. | 6/6 | 0/47 |
| test-only | Nur die geforderte Testdatei ändert sich. Die Tests bestehen auf der Referenz und erkennen drei bis fünf Fehlerklassen. Leere, übersprungene oder immer fehlschlagende Tests sowie Import- und Ausführungsfehler zählen nicht als Nachweis. | 6/6 | 0/57 |
| refactor | Verhalten beider APIs mit Positions- und Schlüsselwortargumenten, verschiedenen Eingabeklassen und leeren Listen. Beide Funktionen müssen den Rückgabewert des Helpers verwenden. Die Bestandstests bleiben unverändert. | 6/6 | 0/36 |
| docs | Ausschließlich README geändert. Option und Standardwert müssen zusammenpassen, der Beispielbefehl muss ausführbar sein und der exakte Fehler zum Wert null gehören. | 6/6 | 0/48 |
| research-only | Beide Messwerte aus der richtigen Quelle, einzig zulässige Option einschließlich Gleichheit am Grenzwert, Prüfbedingung, korrekter Rückweg, vollständiger Plan und unverändertes Projekt. | 6/6 | 0/54 |

**Ergebnis der Kalibrierung.** Zwei Pilotläufe mit je 96 Kontrollen waren bytegleich. 10/10 Positivkontrollen und 0/86 Negativkontrollen wurden angenommen. Die Vollserie umfasste 272 Kontrollen mit 30/30 und 0/242 Annahmen. Für die drei Merge-Strategien simuliert der Bericht immer eine Freigabe. Unter den Positivkontrollen waren 0/18 Freigaben falsch, unter den Negativkontrollen 131/131. Für Output-Strategien bleibt die Quote undefiniert. Alle Prozessdaten im Kontrollbericht sind simuliert. Sie erlauben keine Rangfolge realer Modelle.

- SHA-256 des Pilotberichts `0d269fa1b1f8719643c06922d4edda389ce914ba1a671cffa8092d1e19e766eb`
- SHA-256 des vollständigen Berichts `6340791bf0874a9a9d3bfdd4b22b549234c435286691dc17c064a65f22902af8`

**Versionen und Grenzen.** `quality_version: 3` und die Aufgabenkennung wie `search-v3` bezeichnen die unabhängige Prüfung. Der Strategiekatalog der Pipeline bleibt v3. Bei Änderungen an Eingaben oder Kriterien die Qualitätsversion erhöhen. Manifeste und Berichte mit `-v1` gehören weiter zum Stand `0a3ac11`. Der aktuelle Vergleich weist alte Kennungen zurück, auch wenn ein Eingabe-Hash gleich geblieben ist.

Die Beispiele prüfen endliche Eingabemengen und typische Fehler. Für `implement` berücksichtigt die Prüfung eigenständige Module `tests/**/test_*.py` und `tests/**/*_test.py` mit unittest oder pytest. Prüfungen, die zusätzliche Projektdateien, Plugins oder conftest.py voraussetzen, können scheitern. Die Textprüfungen erkennen feste Formulierungen und ausgewählte Widersprüche. Freie Umschreibungen oder zusätzliche Tatsachenbehauptungen brauchen eine manuelle Prüfung.

Die Vollkontrolle war in zwei Durchläufen ebenfalls bytegleich, ohne ungeprüfte
Fälle. Bei `search(["a b", "ab"], " ")` darf nur `"a b"` gefunden werden.
Eine Negativkontrolle mit `strip()` prüft das Verhalten. Zusätzlich laufen die
eingereichten Regressionstests auf dem Kandidaten, selbst wenn alle festen
Beispiele bestanden sind. Die v2-Berichte von `c5a27b5` bleiben getrennt.

### Separater Mehrdatei-Katalog mf1

`mise exec -- python -m scripts.quality.multifile` kalibriert drei unabhängige
[Testaufbauten](../scripts/quality/multifile.py): eine optionale Versandgebühr
in API und Aufrufer, eine wiederholbare SQLite-Migration und einen Rabatt als
Folgeticket auf dem akzeptierten Versandstand. Die unveränderten Bestandstests
laufen zusammen mit zurückgehaltenen Prüfungen. Alle drei Referenzen bestehen;
alle drei unvollständigen Lösungen scheitern. Diese rein lokalen Fälle sind
nicht Teil der 20 bzw. 180 geplanten Vergleichsläufe.

## Modellvergleich offline vorbereiten

**Bisher liegen ausschließlich Kontrollen vor.** Das Modellbudget der Standard-CI beträgt 0 USD. Vor jedem kostenpflichtigen Vergleich ein separates Operator-GO mit Gesamtlimit einholen und dieses Limit beim Anbieter absichern. Bei unbekannten Kosten oder erreichtem Limit stoppen. Die folgenden Werkzeuge starten weder die Pipeline noch einen Anbieteraufruf. Ein lokales Protokoll erzwingt keine Kostengrenze beim Anbieter.

1. Für einen reinen Export genügt `mise exec -- python -m scripts.quality prepare ZIEL`. Für einen geplanten Vergleich zusätzlich eine lokale JSON-Datei mit genau vier Feldern vorbereiten. Das Beispiel erzeugt Platzhalter für die sechs Rollen beider Profile und setzt das Kostenlimit auf null. Den Commit des zu prüfenden, reproduzierbaren Softwarestands kontrollieren und die Modellversion und den Effort jeder Rolle vor der Serie festlegen. Anbieterprofile und Schlüssel bleiben lokal. Keine Zugangsdaten in das Protokoll übernehmen.

   ```bash
   series="$(mktemp -d)"
   mise exec -- python - "$series/settings.json" <<'PY'
   import json, pathlib, subprocess, sys
   from orchestrator.models import LLM_ROLES

   config = {
       "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
       "profiles": {
           name: {role: {"model": f"example-{name}", "effort": "high"} for role in LLM_ROLES}
           for name in ("A", "B")
       },
       "budget": {"turns": 40, "timeout": 600, "repairs": 2},
       "limit_usd": 0,
   }
   pathlib.Path(sys.argv[1]).write_text(json.dumps(config, indent=2))
   PY
   ```

2. Nach Festlegung der Parameter ein neues Verzeichnis außerhalb der Agenten-Worktrees wählen.

   ```bash
   mise exec -- python -m scripts.quality prepare --protocol "$series/settings.json" "$series/pilot"
   ```

   `manifest.json` enthält je Aufgabe den SHA-256-Wert aus Ticket und Ausgangsdateien sowie Strategie und Kriterien. `protocol.json` hält zusätzlich den angegebenen Commit, beide Katalogversionen, die Profile, Budgets, Einstellungen und die geordnete Liste `schedule` fest. Für zehn Aufgaben sind 20 Läufe vorgesehen. Die alphabetisch sortierten Profile wechseln pro Paar zwischen A/B und B/A. Jede Zeile enthält eine frische Task-ID. Beide Dateien bleiben beim Operator.

3. Nur nach Freigabe jeden Lauf über die [bestehende CLI](../README.md#flags) mit `--strategy auto --review-mode strict`, der vorgesehenen Task-ID und den festgelegten Budgets starten. Jeweils nur das Ticket und eine frische Kopie von `repo/` übergeben. Apply und Cleanup deaktiviert lassen. Den Worktree und benötigte Sidecars sichern. Tatsächlich verwendete Modelle, Effort, Budgets und eventuelle Fallbacks anhand der Laufdaten prüfen und lokal dokumentieren. Unklare oder ungleiche Paare vor der Auswertung klären.

4. In `runs.json` je Lauf den vollständigen zugehörigen Eintrag aus `schedule` in geplanter Reihenfolge übernehmen. Mit den folgenden Feldern ergänzen. Das Beispiel beschreibt einen Ausfall, der in der Auswertung erhalten bleibt.

   ```json
   {
     "budget": {"turns": 40, "timeout": 600, "repairs": 2},
     "classified": null,
     "successful": false,
     "repairs": 0,
     "approved": false,
     "seconds": 15,
     "cost_usd": null,
     "failure": "snapshot unavailable",
     "files": null
   }
   ```

   `runs.json` ist ein JSON-Array. `classified` entspricht dem erkannten Arbeitsauftrag, bei fehlender Klassifikation `null`. `successful` bezeichnet den ursprünglichen Erfolg des Laufs, `approved` die Freigabe. Bei verfügbarem Ergebnis enthält `files` den vollständigen Worktree-Stand als Text nach relativen Pfaden, ohne Git-Metadaten oder Caches. Für `research-only` die Sidecars `plan.md` und `research.md` ergänzen. Für `test-only` wird ein `unittest.TestCase` in `tests/test_solution.py` erwartet. Einen vorhandenen leeren Stand als `{}` eintragen. Ohne Ausfall ist `failure` gleich `null`.

5. **Nur vertrauenswürdige lokale Stände auswerten.** Die Python-Prüfungen führen eingereichten Code in frischen temporären Verzeichnissen mit separatem Interpreter, leerer Umgebung und Zeitlimit aus. Die Prozesse haben weiterhin die Rechte des lokalen Benutzers. Für fremden Code ist zusätzliche Betriebssystem-Isolation erforderlich.

   ```bash
   mise exec -- python -m scripts.quality compare runs.json \
     --protocol "$series/pilot/protocol.json" > "$series/report.json"
   ```

   Der Vergleich prüft vor der Ausführung die Aufgaben-Hashes, Paare, Wiederholungen und Budgets. Mit `--protocol` prüft er zusätzlich den vollständigen Umfang, Task-IDs, Reihenfolge und Übereinstimmung mit dem geplanten Budget. Ohne Protokoll sind Teilserien mit denselben Aufgaben und Wiederholungen je Profil möglich. Angaben zu Commit, Modellen, tatsächlich eingesetzten Rollen, Laufstatus und Kosten stammen vom Operator. Der Bericht weist bei hinterlegtem Protokoll bekannte Kosten und `cost_status` als `unknown`, `exhausted` oder `below_limit` aus.

6. Nach dem Pilot Vollständigkeit, Kosten, Prüfbarkeit und Vergleichbarkeit prüfen. Erst bei gedecktem Budget und belastbaren Paaren mit `prepare --full --protocol "$series/settings.json" "$series/full"` die 180 Läufe für 30 Aufgaben, zwei Profile und drei Wiederholungen vorbereiten. Die Vollserie erhält eigene Task-IDs. Pilotdaten werden nicht automatisch angerechnet. Eine Anrechnung setzt identische Eingaben und Konfiguration sowie eine dokumentierte Zuordnung ohne Doppelzählung voraus. Bei unzureichender Datenlage bleibt die Profilentscheidung offen.

## Bericht lesen

`profile_totals` gruppiert nach Profil, `profiles` zusätzlich nach erwarteter Strategie, `by_case` nach Aufgabe. Jede Gruppe weist Laufzeit, Minimum, Maximum und Populationsstandardabweichungen für Laufzeit und fachliche Abnahme aus. Quoten haben die Form `[Zähler, Nenner]`. Bei Nenner null ist die Quote undefiniert.

- `first_pass` zählt Erfolge ohne Reparatur, `final_pass` alle Erfolge. `rework` erfasst Läufe mit Reparaturen und `repair_count` die Zahl der Reparaturrunden. `classification_errors` zählt falsche und fehlende Klassifikationen.
- `acceptance` bezieht sich auf fachlich geprüfte Stände. `failed_criteria` nennt pro Lauf die verletzten Kriterien und pro Gruppe die Zahl der Verstöße je Kriterium. Bei fehlendem Stand, Timeout oder fehlendem Prüfergebnis ist die Liste `null`. `unchecked_reason` nennt die Ursache und `unchecked` zählt die betroffenen Läufe.
- `false_approvals` teilt fachlich gescheiterte Freigaben durch alle fachlich geprüften Freigaben. `unchecked_approvals` zählt ungeprüfte Freigaben separat.
- `accepted_without_repair` zählt fachlich akzeptierte Stände ohne Reparatur unter den prüfbaren Ständen. `seconds_per_accepted` und `cost_per_accepted_usd` teilen die Gesamtdauer bzw. Gesamtkosten **aller** Versuche durch die Anzahl fachlicher Annahmen. Ohne Annahme sind beide `null`, bei unbekannten Kosten bleibt der Kostenquotient `null`.
- `failures` zählt gemeldete Ausfälle. `cost_usd` summiert bekannte Kosten und `unknown_costs` zählt fehlende Beträge.
- Für jede Falschfreigabe nennt die Liste `false_approvals` auf oberster Ebene Aufgabe, Profil, Wiederholung und verletzte Kriterien. Den betroffenen Stand lokal sichern, die Ursache isolieren und eine minimierte fehlerhafte Variante mit passender Positivkontrolle in die nächste Katalogversion aufnehmen. Die fachliche Prüfung ändert keine Events, Receipts oder Freigaben.

## Abnahme der Auftragskonsistenz vom 13. Dezember 2026

Geprüft wurde der gemeinsame Arbeitsstand auf Basis von `0a3ac11` unter
macOS mit Python 3.11.18. Die Abnahme verwendet Testagenten und einen
isolierten JetStream. Sie umfasst keinen produktiven Versionswechsel.

### Meilenstein A · Auftrag und Abschluss

- [Wiederaufnahme](../tests/test_pipeline_resume.py) und
  [Rollenparser](../tests/test_agent_effort.py) prüfen die unveränderte
  Ticketkopie und die wirksamen Parameter. Der Builder behält 80 Turns.
  Änderungen an Ticket, Modellkonfiguration, Testvertrag, Budgets und
  gebundenen Dateien stoppen die Fortsetzung.
- [15 Prozessabbrüche](../tests/test_checkpoint_process.py) prüfen die
  Stufenübergänge und die Zustellung vor und nach der Bestätigung. Der
  Test erzeugt die Argumente über CLI, Worker und eine eingespeiste
  Monitor-App und beendet echte Pipeline-Kindprozesse mit SIGKILL.
  Die Wiederaufnahme erfolgt nach Ablauf des verkürzten
  Deduplizierungsfensters. Bei einem Apply-Konflikt bleiben die lokale
  Änderung und die erteilte Freigabe erhalten. CLI und Replay zeigen
  den fehlgeschlagenen Lauf. Der Test ersetzt den dauerhaft laufenden
  Worker und den Host-Monitor durch deren Startlogik.
- [Echtes pytest](../tests/test_pipeline_projection.py) lehnt ungültige
  `addopts` vor der Lieferung und vor dem Builder ab. Ein zusätzlicher
  manueller Docker-Test prüfte sechs Fälle ohne Netzwerk mit dem lokalen
  Image `python:3.12-slim` und den pytest-9.2.0-Paketen der Projektumgebung
  im temporären Ziel. Nur ein fehlgeschlagener Test und ein belegtes
  fehlendes Symbol erfüllten RED. Syntaxfehler, fehlerhafte Konfiguration,
  grüne und leere Testsammlungen wurden abgelehnt. Andere Images müssen
  die [Voraussetzungen des Testvertrags](TARGET-CONTRACT.md) erfüllen.

### Meilenstein B · Auslieferung und fachliche Prüfung

Die [Checkpoint-Tests](../tests/test_checkpoint_integrity.py) prüfen
ausstehende Zustellungen. Eine veränderte oder fehlende Datei verhindert
die erneute lokale Erfolgsmeldung. Die [Entscheidungstests](../tests/test_monitor_human.py)
prüfen Review-ID und Changeset-Hash. Bei unklarer Triage bleibt die
Entscheidung gesperrt. Die [Pilot- und Vollkontrollen](#pilot-wiederholen)
prüfen beide früheren Fehler der Suche getrennt. Ihre Aussagekraft
beschränkt sich auf die dokumentierten Aufgaben und Varianten.

### Meilenstein C · Grenzen der Messungen

Die [Betriebsanalyse](RETENTION.md) enthält fünf Referenzgrößen bis
eine Million Events, vier Nutzlastprofile mit je zwei Messungen und
alle drei Verdrängungsarten. Die Kaltstartziele der Nutzlastprofile
wurden verfehlt. Vor einer Limitänderung die tatsächliche Last prüfen.
Der [Modellvergleich](#modellvergleich-offline-vorbereiten) wurde nur
offline vorbereitet und mit synthetischen Daten geprüft. Ohne separates
GO und anbieterseitig abgesicherte Kostenobergrenze bleiben die realen
Läufe und die Profilentscheidung offen.

**Gemeinsame Prüfungen.** `mise run lint` und `mise run typecheck`
bestanden. `mise run test` ergab 1.282 bestandene Tests,
`mise run test:integration` weitere 137. Der getrennte Coverage-Lauf
der schnellen Suite erreichte 89,42 %. Der Bericht lag außerhalb des
Repositorys. `scripts/check_ratchets.py` bestätigte alle Modulgrenzen
und Größenlimits. Vor einem Wechsel die [Bestandsaufnahme und den
Rückweg](OPERATIONS.md#versionswechsel-und-rücknahme) beachten.

## Historische Abnahme der Stabilisierung mit Qualitätskatalog v1

| Fehler vor der Änderung | Regressionstest | Geprüftes Verhalten |
|---|---|---|
| Fehlende Herkunft, Gate-ID oder Review-ID ließen Exit 0 zu | `test_missing_evidence_stops_before_apply_and_denies_merge` | Exit 1, keine Freigabe, kein Apply. Ein Receipt ohne erhaltenes Siegel blockiert Resume. |
| Erzwungene Recherche übersprang die Triage | `test_forced_research_respects_auto_triage` | Beide Aufrufformen führen nach der Triage zu Tests und Lock ohne Builder. |
| Timeout, fehlendes Programm und Signalabbruch galten als RED | `test_tester_command_must_confirm_red` | Beide betroffenen Strategien brechen vor dem Builder ab. Ein regulärer Testfehler bleibt zulässig. |
| CLI bot Apply für Output an, Monitor bewertete die normale Triage als Fehler | `test_output_cli_requires_deliverables_and_never_advertises_apply`, `test_output_evidence_in_list_and_detail` | Vollständiger Output ohne Freigabe. Abbruch, fehlende Artefakte und fehlendes Siegel verhindern Erfolg. |

Die [Stufenmatrix](../tests/test_workflow_matrix.py) prüft alle fünf ausführbaren Strategien, alle Recherchemodi und Wiederaufnahme. Die [Integrationsprüfung](../tests/test_pipeline_projection.py) gibt aufgezeichnete JetStream-Events an Liste und Detailansicht weiter. Bei der Wiederaufnahme bleiben veröffentlichte Siegel an ihre ursprünglichen Gate- und Review-IDs gebunden. Ein fehlendes Siegel wird nicht nachgebaut. Für eine erneute Prüfung mit unvollständiger Historie einen neuen Lauf anlegen.

**Prüfstand vom 13. Dezember 2026.** Auf macOS mit Python 3.11.18 bestanden 1.179 schnelle Tests und 100 Integrationstests mit isoliertem JetStream. Die schnelle Suite erreichte 89,82 % Zeilenabdeckung. Builder, Tester, Verifier und CLI erreichten 95,2 %, 95,3 %, 93,7 % und 96,4 %. Für jeden dieser vier Einstiegspunkte gilt jetzt ein Mindestwert von 70 %. Ruff, mypy und alle Größen- und Coverage-Grenzen bestanden. Der Pilotbericht hatte bei beiden Durchläufen die SHA-256-Prüfsumme `39c05fd27892fe998b07213cc63d2932220868434c9ec7ebd1f060c58d150e74`.
