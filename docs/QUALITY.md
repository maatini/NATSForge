# Ergebnisqualität unabhängig prüfen

Stand 15. Dezember 2026 · [Abnahme der Auftragskonsistenz](#abnahme-der-auftragskonsistenz-vom-13-dezember-2026) · [Ergebnismatrix der CLI](../README.md#ergebnis-eines-laufs)

[Unabhängige Qualitätssicherung · Offline-Kalibrierung und A–D-Probelauf](REVIEW-CALIBRATION.md) · [Entwicklungsplan](superpowers/plans/2026-12-14-unabhaengige-qualitaetssicherung.md) · 14.12.2026, keine Betriebsfreigabe.

Die [Projektbewertung vom 13. Dezember 2026](ANALYSE.md) ordnet die Messungen für `268d23a` ein. Die 79/100 Punkte sind ein gewichtetes technisches Urteil, keine Lieferquote. Siehe insbesondere den [Vergleich von Vertrags- und Prüfkriterien](ANALYSE.md#drei-reproduzierte-befunde).

Bei `search(["SS"], "ß")` ist `["SS"]` der erwartete Treffer. Die frühere Prüfung akzeptierte `query.lower() in s.casefold()`. Der [Qualitätskatalog v4](../scripts/quality/catalog.py) prüft beide Argumente mit Unicode-Beispielen. Eine korrekte Suche ohne die geforderten Regressionstests scheitert unabhängig davon an den beiden Testkriterien.

## Teststand vom 15. Dezember 2026

Basis `dc7f2a2` mit zwei Korrekturen am Testaufbau, ohne Änderungen am
Produktivcode. Linux ARM64, Python 3.11.18, Go 1.27.5 und ein isolierter
NATS-Server 2.11.17 mit JetStream. Für die Wiederanlauftests liegt das
Testprojekt wie im Monitor unter `targets/` statt `examples/`.

| Prüfung | Ergebnis |
|---|---|
| `mise run test` | 1.494 schnelle Tests bestanden |
| `mise run test:all` | 1.670 bestanden, davon 176 Integrationstests, keine übersprungen |
| [Coverage und Größenlimits](../README.md#tests) | 89,61 % Zeilenabdeckung der schnellen Suite (Minimum 85 %), alle 25 Modulgrenzen und Größenlimits eingehalten |
| `mise run lint` und `mise run typecheck` | Ruff ohne Befund, mypy ohne Fehler in 84 Dateien |

Die Zahlen belegen den lokalen Testlauf, keine Modellqualität oder
Dauerlast. Live-Modellvergleiche und `bench:stream` sind separate Prüfungen.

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

## Kalibrierung von Version 4 (13. Dezember 2026)

Linux aarch64, Python 3.11.18, keine Modelle. Die 30 Aufgaben und das
Strategieverzeichnis v3 bleiben getrennt von der **Prüfversion 4**. Export,
Manifest, Protocol und Bericht neu erzeugen; keine alten Vergleichsläufe oder
IDs umetikettieren. Pilot (10 Aufgaben) und volle Kalibrierung (30) jeweils
zweimal ausführen, `cmp` der beiden JSON-Dateien muss erfolgreich sein.

| Kontrollen | Referenzen angenommen | Fehlerhafte angenommen | Ungeprüft | SHA-256 des Berichts (beide Läufe) |
|---|---:|---:|---:|---|
| Pilot | 10/10 | 0/87 | 0 | `b9db6f9a3ba583ec5ae765bcb1d5e6a402e2ed844f0c7638f88456e6de06f855` |
| Voll | 30/30 | 0/243 | 0 | `4005ba61076fccb08da5f5e06851a5e1c90ce084015643758a3600f4e30f918e` |

Die 132 von 132 erkannten Fehlfreigaben der Vollkontrolle sind absichtlich
positiv markierte Negativfälle der Merge-Strategien. **Keine gemessene
Modellquote.** Die korrekten Varianten haben 0/18 Fehlfreigaben.

**Abschlussprüfung des Arbeitsstands:** Lint und Typprüfung erfolgreich;
schnelle Suite 1.369 bestanden, mit isoliertem JetStream 1.543 bestanden.
Je zwei Go-Szenarien übersprungen (siehe mf2). Coverage 90,06 %; Größen- und
Coverage-Prüfung bestanden. Keine reale Modellserie, kein Zielgeräte- oder
Langzeitnachweis. [Vertragsregeln](superpowers/specs/2026-12-13-acceptance-v1.md)
vor dem Betrieb durch den Operator abnehmen lassen.

### Bisherige Kalibrierung v3 (separat archiviert)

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

### Neue Eingabemengen in v4

[Variationen](../scripts/quality/examples.py) prüfen Leerzeichen am Rand und
innen, Tabs, leere Werte, Unicode, Duplikate, Reihenfolge und unveränderte
Eingaben. Die Sollwerte für die Suche sind explizite Beispiele, für andere
Aufgaben u. a. Zähler, Rotation einer `deque`, Gruppengrenzen und Überschreibungen
mit leeren Werten, `False` und `0`. Neben der Normalisierung einer Suchanfrage wird auch ein
`strip()` auf Listenelementen erkannt: `search([" a", "a"], " ")` muss
`[" a"]` liefern, unabhängig von eingereichten Tests. `counterexamples`
enthält je verletztem Verhaltenskriterium die kürzeste geprüfte Argumentliste
(nach JSON-Länge). Das ist kein globales Minimum über alle Eingaben.

### Separater Mehrdatei-Katalog mf2

`mise exec -- python -m scripts.quality.multifile` prüft die drei bisherigen
[Aufbauten](../scripts/quality/multifile.py) von mf1 (Versand-API, SQLite,
Folgeticket) und je zwei weitere zu API-Kompatibilität, Datenmigration,
Backend und Darstellung, Go-Modulen, Wiederanlauf und Folgetickets. Nur
kurzlebige Testverzeichnisse, keine Änderungen an Beispielprojekten. Pro Fall
sind Bestandstests und ggf. `go.mod` geschützt. Zwei verschiedene Teillösungen
müssen bei den unabhängigen Prüfungen scheitern, nicht am Dateischutz.

Am 15. Dezember 2026 mit Go 1.27.5: **15/15 Referenzen angenommen,
30/30 Teillösungen abgelehnt**. Am 13. Dezember waren ohne Go nur 13 Fälle
prüfbar. Bei `cap-mf2` und `floor-mf2` fehlen im unveränderten Ausgangscode
`Capped` bzw. `AtLeast`. Die Abnahmetests kompilieren dort nicht. Der Test
prüft deshalb ausdrücklich auf `Unchecked` (kein Testurteil). Für beide
Teillösungen pro Fall bleibt ein tatsächliches negatives Testurteil Pflicht.
Nicht in die geplanten 20 oder 180 Vergleichsläufe aufnehmen.

## Modellvergleich offline vorbereiten

Erst nach Freigabe der Vertragsregeln und Abnahme der Offline-Prüfungen den
Vergleichsstand einfrieren. Zusätzlich zum JSON-Protokoll Preisbasis und
Abbruchregeln dokumentieren, keine Schlüssel. Zwei getrennte Freigaben:
zunächst **20 Pilotläufe**, nach manueller Untersuchung der Fehlfreigaben
ggf. **180 neue Läufe**. Pilot nicht mitzählen. Vorab Zielwerte vereinbaren:
End-to-End mindestens 75 %, fachliche Akzeptanz mindestens 85 %, ungeprüft
unter 10 %, Fehlfreigaben unter 5 % der geprüften Freigaben. Nenner und
Unsicherheit angeben. Bei Modellwechsel oder nicht vergleichbaren Paaren
stoppen, bei unzureichenden Daten keine Profilentscheidung treffen.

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

6. Nach dem Pilot Vollständigkeit, Kosten, Prüfbarkeit und Vergleichbarkeit prüfen. Erst bei gedecktem Budget und belastbaren Paaren mit `prepare --full --protocol "$series/settings.json" "$series/full"` die 180 Läufe für 30 Aufgaben, zwei Profile und drei Wiederholungen vorbereiten. Die Vollserie erhält eigene Task-IDs. Die Pilotdaten bleiben separat und zählen nicht zur Vollserie. Bei unzureichender Datenlage bleibt die Profilentscheidung offen.

## Bericht lesen

**Berichtsschema v4:** `total` umfasst alle gestarteten Läufe,
`strategy_totals` gruppiert nach erwarteter Strategie, `profile_totals` gruppiert nach Profil, `profiles` zusätzlich nach erwarteter Strategie, `by_case` nach Aufgabe. Jede Gruppe weist Laufzeit, Minimum, Maximum und Populationsstandardabweichungen für Laufzeit und fachliche Abnahme aus. Quoten haben die Form `[Zähler, Nenner]`. Bei Nenner null ist die Quote undefiniert.

- **`end_to_end`** zählt nur erfolgreich gelieferte und fachlich akzeptierte Stände unter allen gestarteten Läufen. `end_to_end_without_repair` verlangt zusätzlich null Reparaturen. `checkability` zählt prüfbare Stände unter allen Starts. Neun Timeouts ohne Snapshot und eine erfolgreiche, sofort akzeptierte Lieferung ergeben `end_to_end: [1,10]` (10 %), `end_to_end_without_repair: [1,10]` (10 %), `checkability: [1,10]` (10 %) und `acceptance: [1,1]` (100 %). `[0,0]` ist keine Prozentangabe. Fehlende geplante Starts führen mit `protocol.json` zum Abbruch, nicht zu künstlichen Beobachtungen. Doppelte `task_id` sind auch zwischen Profilen ungültig.
- `seconds_per_delivery` und `cost_per_delivery_usd` rechnen den Aufwand aller Starts auf die Zahl der erfolgreichen fachlichen Lieferungen um. Ohne Lieferung sind beide `null`, bei fehlenden Kosten bleibt der Kostenwert `null`.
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
