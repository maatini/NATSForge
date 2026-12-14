# Testplan: NATSForge an realen Softwareaufgaben prüfen

14.12.2026 · **Vorschlag, keine Betriebs- oder Kostenfreigabe.** Grundlage: die bereitgestellte Benchmark-Übersicht und der NATSForge-Arbeitsstand auf `e962a7d`.

**Umsetzung 14.12.2026:** [Offline-Werkzeuge und Bedienung](../../BENCHMARKS.md) · [fünf Ticketentwürfe](../../../benchmarks/lite-v1.json). B1: Beide Datenrevisionen und den Harness festgelegt, Auswahl und Import online und offline identisch reproduziert. Lizenzprüfung, Ticketbestätigung, Basis- und pytest-Eignung bleiben offen. B2 ist eine Sperre anhand externer Nachweise, keine bereitgestellte Sandbox. Für B3/B4 sind Aufträge, Ergebnisprüfung und Replay implementiert und synthetisch getestet; keine echte Kalibrierung oder Modellserie. Die beiden zusätzlichen Regressionsläufe ergeben insgesamt 22 externe Kontrollen.

**Leitfrage:** Wie oft liefert die Fabrik eine automatisch freigegebene Änderung, die den gemeldeten Fehler behebt und die geprüften Bestandsfunktionen erhält? Wie oft lässt sie eine fehlerhafte Änderung durch? Beide Zahlen gehören zusammen: Ein System, das alles ablehnt, liefert nichts.

**Einstieg:** Erst den Prüfstand ohne Modelle kalibrieren. Dann fünf Python-Aufgaben aus SWE-bench Lite mit der heutigen Fabrik bearbeiten. Erst nach Auswertung der Abweichungen auf 20 und 50 Aufgaben erweitern. Ein Modelllauf muss nicht denselben Patch erzeugen; reproduzierbar sein müssen Eingaben, Prüfbedingungen und das Urteil über einen eingefrorenen Patch.

## 1. Drei getrennte Prüfungen

| Prüfung | Was sie beantwortet | Was sie nicht belegt |
|---|---|---|
| [Schnell- und Integrationstests](../../../README.md#tests) | Funktionieren Pipeline, Sperren, Reparaturen, Review-Bindung und Replay wie vereinbart? | Ob ein echtes Modell das Issue löst |
| [Qualitätskatalog v4](../../QUALITY.md) mit 10 Pilot- und 30 Vollaufgaben | Erkennt der Auswerter bekannte richtige und gezielt falsche Lösungen? | Modellqualität oder Generalisierung auf unbekannte Aufgaben |
| Geplante externe Prüfung | Besteht genau der eingereichte Stand die zurückgehaltenen Prüfungen eines realen Projekts? | Vollständige Fehlerfreiheit, Wartbarkeit oder Erfüllung aller nicht getesteten Auflagen |

Die neue Serie bleibt getrennt vom lokalen Profilvergleich mit 20/180 **Läufen** und der Reviewer-Kalibrierung. Sie ändert keine Freigabe. Keine neuen Rollen, Strategien, Eventtypen, Startwege oder Monitorfunktionen. Der externe Auswerter ist kein zweites Produktions-Gate.

## 2. Arbeitspakete mit Abnahmekriterien

### B0 · Heute wiederholbar: Auswerter kalibrieren (0 Modellkosten)

- [x] In der eingerichteten [mise-Umgebung](../../../README.md#1-projekt-einrichten) Prüfrevision, lokale Abweichungen, Plattform und Python-Version notieren. Nur die vertrauenswürdigen Projektkontrollen verwenden.
- [x] Schnelltests und beide Kontrollserien ausführen. Das Berichtsverzeichnis außerhalb aller Agenten-Arbeitsbereiche halten.

```bash
set -eu
mise run test
out="$(mktemp -d)"
for n in 1 2; do
  mise exec -- python -m scripts.quality controls > "$out/pilot-$n.json"
  mise exec -- python -m scripts.quality controls --full > "$out/full-$n.json"
done
cmp "$out/pilot-1.json" "$out/pilot-2.json"
cmp "$out/full-1.json" "$out/full-2.json"
shasum -a 256 "$out"/*.json
```

**Abnahme:** Beide Berichtspaare sind bytegleich. Soll laut [v4-Kalibrierung](../../QUALITY.md#pilot-wiederholen): Pilot 10/10 Referenzen angenommen, 0/87 fehlerhafte Varianten angenommen; Vollkontrolle 30/30 und 0/243; jeweils 0 ungeprüft. Abweichungen untersuchen, nicht die Sollwerte automatisch ersetzen. Beispiel: `search(["SS"], "ß")` muss `["SS"]` liefern; eine einseitige Unicode-Normalisierung soll scheitern.

**Nachweis 14.12.2026:** Auf Linux aarch64 mit Python 3.11.18 in einer temporären Kopie des Arbeitsstands (einschließlich lokaler Änderungen an Verifier und Qualitätsprüfung, ohne lokale Provider-Konfiguration) alle Sollwerte erreicht. Beide Paare waren bytegleich, beide SHA-256-Werte entsprechen der verlinkten v4-Kalibrierung. Schnelltests: 1.397 bestanden, 2 übersprungen, 174 abgewählt. Keine externen Aufgaben oder Modelle ausgeführt. Vor einer Vergleichsserie B0 am festgeschriebenen Stand wiederholen.

### B1 · Fünf Aufgaben auswählen und einfrieren (ohne Agenten)

- [ ] Einen konkreten [Lite-Datensatz](https://huggingface.co/datasets/princeton-nlp/SWE-bench_Lite) samt Split, Revision, Lizenz und passendem [offiziellen Harness](https://github.com/SWE-bench/SWE-bench) festhalten. Keine beweglichen `main`- oder `latest`-Referenzen. Nutzungs- und Weitergaberechte für Repos und Provider prüfen.
- [ ] Für den Pilot nur Python-Bugfixes mit ausführbarem internem pytest-Vertrag, nicht leeren `FAIL_TO_PASS` und `PASS_TO_PASS` und offline installierbaren Abhängigkeiten zulassen. Mindestens drei Repositories, höchstens zwei Aufgaben pro Repo. Nach `SHA256("natsforge-lite-v1:" + instance_id)` aufsteigend auswählen. Ausschlüsse samt Grund und Nachrückreihenfolge vor dem Modellstart dokumentieren.
- [ ] `problem_statement` ohne Lösungshinweise aus Referenz oder Tests in ein Ticket überführen. Nach [Abnahmevertrag v1](../specs/2026-12-13-acceptance-v1.md) ist jede nicht leere Freitextzeile Pflicht. Überschriften, Logs und Beispiele deshalb nicht blind übernehmen. Original, Zuordnung der Aussagen, Übersetzungsversion und vom Operator bestätigtes Ticket getrennt sichern. Unklarer Auftrag → zurückstellen. Angepasste Tickets ergeben einen internen Vergleich, keinen offiziellen Ranglistenwert.
- [ ] Für jede Aufgabe die tatsächliche Basis im Ziel prüfen: `HEAD` entspricht `base_commit`, Arbeitsbaum sauber, keine späteren Commits, Lösungen oder fremden Arbeitskopien zugänglich. Im Pilot den eingebauten Python-Vertrag bevorzugen. Ein nicht eingechecktes `factory.toml` gelangt nicht automatisch in den Worktree. Benötigte Anpassungen später als eigene versionierte Zielbasis mit nachgewiesener Differenz zur Originalbasis behandeln.

**Abnahme:** Fünf vollständige Kandidatendossiers, noch keine ausgewiesenen Benchmark-Ergebnisse. Erst B2/B3 entscheiden über die Aufnahme. Keine Auswahl nach Erfolg der Fabrik; nach Einfrieren der Suite keine stillen Ersetzungen.

### B2 · Agenten und externe Abnahme voneinander isolieren

Vor dem ersten fremden Testlauf die Grenzen aus dem [Threat Model](../../THREAT-MODEL.md) nachweisen. `FACTORY_SANDBOX=docker` isoliert nur den Testbefehl. Zwei Ordner unter demselben Benutzer reichen nicht.

| Bereich | Darf sehen und tun | Darf nicht |
|---|---|---|
| Operator | Manifest, Lösungsschlüssel, Zeitplan, Protokoll und Auswertung getrennt verwalten | Schlüssel oder externe Befunde in Ticket, Arbeitsbaum oder Reparaturgrund kopieren |
| Wegwerfumgebung der Fabrik | Nur freigegebenes Ticket, Basis, Werkzeuge, eigene Tests, isoliertes JetStream und kontrollierten Modellzugang nutzen | Auf Host-Dateien, Docker-Socket, andere Läufe, frei zugängliches Netz, Testsatz oder Referenz zugreifen |
| Externer Prüfer | In frischer isolierter Umgebung Basis, **einen** Patch und offiziellen Testvertrag zusammenführen; Resultate außerhalb des Kandidatenprozesses auswerten | Providerzugänge, Fabrik-JetStream oder schreibbare gemeinsame Caches verwenden; Freigaben ändern |

- [ ] Images und Abhängigkeiten vorab bereitstellen. Testausführung ohne Netz und Secrets mit festen CPU-, RAM-, Platten- und Zeitlimits. Agentenzugang zum Modell über begrenzten Vermittler, keine dauerhaften Provider-Schlüssel im Ziel. Kein Zugriff auf öffentliche Issue-Lösungen; öffentliche Benchmarks können trotzdem in Trainingsdaten enthalten sein.
- [ ] Mit harmlosen Kontrollmarkern belegen: Agenten sehen weder Prüfdaten noch frühere Ergebnisse; Prüfumgebung erreicht weder Host noch Modellzugang. Veränderung an Prüfinfrastruktur, nicht vertrauenswürdige Resultate und überschrittene Limits erkennen. Tests im selben Prozess wie Zielcode sind kein manipulationssicherer Beweis.

**Stopp:** Ohne belegte Trennung nur lokale, vertrauenswürdige Kontrollen. Keine fremden Repos auf dem Operator-Host ausführen.

### B3 · Externe Abnahme gegen bekannte Stände kalibrieren

Pro Aufgabe in frischen Umgebungen denselben offiziellen Harness einschließlich `test_patch` nach dessen Regeln ausführen. Einzelne Test-IDs und Status prüfen, nicht bloß den Prozess-Exit. Referenzpatch und Testpatch niemals dem Kandidaten als Teil seiner Lösung mitgeben.

| Eingabe auf `base_commit` | `FAIL_TO_PASS` | `PASS_TO_PASS` | Erwartung |
|---|---|---|---|
| Leerer Patch | Alle vorgesehenen Fehler wie erwartet reproduziert | Alle grün | Fehler nachgewiesen |
| Referenz-`patch` | Alle grün | Alle grün | Lösbarkeit belegt |
| Kontrollpatch mit gezielter Regression | Alle grün | Mindestens ein definierter Test rot | Keine Abnahme trotz Bugfix |
| Kandidat nach Abschluss der Fabrik | Alle grün erforderlich | Alle grün erforderlich | Nur dann extern bestanden, unabhängig von Diff-Ähnlichkeit |

- [ ] Leer- und Referenzpatch je **zweimal** neu aufsetzen: fünf Aufgaben × zwei Stände × zwei Durchgänge = 20 Prüfungen ohne Modell. Für mindestens eine Aufgabe zusätzlich die gezielte Regression nachweisen.
- [ ] Negativtests des Auswerters: fehlende, doppelte, übersprungene oder unerwartet ausgewählte Pflichtfälle, leere Sammlung, Setupfehler, Timeout, nicht anwendbarer Patch, fremder Hash und widersprüchliche Wiederholung. Nichts davon darf als Erfolg oder erwartetes RED zählen. `unchecked` mit Grund von einem belegten fachlichen `failed` trennen.
- [ ] Pro Durchgang Ergebnis nach Test-ID sortieren und Status samt Versionsbindung vergleichen. Zeitstempel, temporäre Pfade und Laufzeiten nur in Rohdaten halten. Bei instabiler Kalibrierung Aufgabe zurückstellen und nach B1 ersetzen, nicht so oft wiederholen, bis sie passt.

**Abnahme:** Alle fünf Aufgaben erfüllen beide Kontrollbedingungen bei beiden Wiederholungen. Regressionskontrolle und alle Fehlerfälle korrekt erkannt. Suite samt Prüfsummen jetzt sperren.

### B4 · Fabriklauf und unabhängige Nachprüfung (nur nach gesondertem GO)

1. Über die [bestehende CLI](../../../README.md#flags) mit eigener Task-ID, `--strategy auto --review-mode strict --research-mode off`, ohne Apply und ohne Cleanup starten. Erwartung `implement`; abweichende Klassifikation, Abbruch oder Eskalation dokumentieren, nicht durch einen zweiten Start ausgleichen.
2. Tester und Builder arbeiten allein mit dem [internen Testvertrag](../../TARGET-CONTRACT.md). Vorab bekannte Bestandstests grün prüfen. RED muss auf neue Tests zurückgehen, GREEN und Tester-Lock bleiben Pflicht. Beim Python-Standard ist Exit 5 niemals erfolgreich. Ein expliziter Vertrag ersetzt den pytest-Hook; weitere Stacks erst nach eigenen RED- und Fehlstartkontrollen zulassen.
3. Nach Ende alle Entscheidungen **vor** der externen Prüfung fixieren. Auch abgelehnte Kandidaten sichern. Den vollständigen letzten Stand inklusive neuer und gelöschter Dateien über die [kanonische Changeset-Logik](../../../orchestrator/changeset.py) erfassen. Basis, Task-ID, letzte Gate-Runde, `changesetHash`, Vertrags- und Review-Bezug sowie Siegel und Receipt, soweit erwartet, abgleichen. JetStream ist interne Evidence, kein authentifiziertes Archiv.
4. Export in einer frischen Kopie rekonstruieren und Hash gegen den geprüften Stand verifizieren. Kein ungeprüftes Filtern von Testdateien. Kollision mit `test_patch`, nachträgliche Mutation oder fehlende Bindung → ungeprüft und untersuchen. Ohne Kandidaten kein fiktiver Leerpatch. Nicht jeder `gate.rejected` stammt vom Verifier; Vorstufenfehler separat führen.
5. Den fixierten Kandidaten nach B3 zweimal prüfen. Bei abweichenden Urteilen als instabil melden. Prüfprotokoll nach Abschluss zusammenführen, keine Rückmeldung an Reparaturschleifen. Separat die Tester-Tests auf Basis, Referenz und Kandidat ausführen: Erkennen sie das Ausgangsproblem und akzeptieren beide Lösungen? Abweichungen prüfen, nicht als automatisches Zusatzveto verwenden.

**Abnahme:** Für jeden geplanten Start liegt ein nachvollziehbarer Status vor. Jede Freigabe ist extern geprüft, jede Abweichung mit Fall-ID und Ursache dokumentiert. Bei ungeprüfter Freigabe, Datenleck oder Identitätskonflikt keine Ausweitung. Falsche Freigaben einzeln untersuchen und als minimierte lokale Kontrollpaare für die nächste Version aufnehmen.

## 3. Was eingefroren und archiviert wird

Die folgenden Artefakte sind ein Vorschlag für den externen Prüfstand, keine neuen produktiven Events. Rohdaten außerhalb der Worktrees zugriffsgeschützt und ohne Zugangsdaten halten. Dateien per SHA-256 binden; vor Ablauf der JetStream-Aufbewahrung auswerten.

| Artefakt | Mindestinhalt |
|---|---|
| `manifest.json` | Suite/Version, Quelle/Revision/Split, `instance_id`, Repo, `base_commit`, Aufgabenfamilie, Sprache, Ticket- und Vertragshash, Basis- und Image-Digests, Architektur, Harness-Commit, Abhängigkeiten, Prüfdaten-Hashes; Lösungsschlüssel separat |
| `protocol.json` | Saubere NATSForge-Revision, Modellversion und Effort je Rolle, erlaubte Werkzeuge, Budgetgrenzen, Abbruchregeln, Preisstand, Seed, Locale/Zeitzone, vorab geordnete Paare `(Instanz, Profil, Wiederholung)` mit frischen Task-IDs |
| Laufakte | Tatsächliche Modelle, Fallbacks und effektive Rollenbudgets, Triage, RED, Repairs, Gate, Review, Freigabe, Event-IDs, Hashes, Snapshot, Zeit, Tokens, Kosten, Abbruchgrund |
| Prüfakte und Bericht | Verifizierter Export, Test-ID-Ergebnisse und Rohlogs je Durchgang, Einstufung, Zähler/Nenner, Abweichungen sowie Ausschlüsse. Getrennt nach Suite, Version, Quelle, Sprache, Schwierigkeit und Profil |

**Wiederholungstest:** Eine zweite Person rekonstruiert ohne Modellaufruf aus Manifest, Laufakte und archivierten Eingaben das Urteil eines erfolgreichen und eines fehlerhaften Falls. Gleiches normalisiertes Ergebnis erforderlich. Doppelte IDs, falsche Revisionen und fehlende Paare sperren den Vergleich. Geänderte Tickets, Prüfungen oder Images erhalten eine neue Version.

## 4. Auswertung: Wo entsteht die Fehlentscheidung?

Für denselben finalen Stand drei Tabellen bilden: tatsächlicher Verifier-Entscheid, Reviewer nur nach Gate-Pass und automatische Gesamtfreigabe gemäß [Outcome](../../../orchestrator/outcome.py) mit gültiger Evidence. Ein grünes Gate allein ist keine Freigabe. Nur explizite, gebundene Ja/Nein-Entscheidungen in die jeweilige Matrix eintragen.

| Intern | Extern bestanden | Extern fachlich fehlgeschlagen |
|---|---|---|
| Positiv | A – bestätigte Annahme | B – Fehlannahme |
| Explizit negativ | C – mögliche Fehlablehnung | D – bestätigte Ablehnung bezogen auf das getestete Verhalten |

`needs_human`, `unavailable`, nicht erreichte Stufen, fehlender Snapshot und `unchecked` separat zählen, einschließlich ungeprüfter Freigaben. C manuell gegen Vertrags-, Qualitäts- und Sicherheitsauflagen prüfen. B nach Ursache aufteilen: Ticket, Tester-Lücke, Gate, Reviewer, externer Prüffehler. Keine nachträgliche Umdeutung des eingefrorenen Berichts.

| Kennzahl | Berechnung |
|---|---|
| Extern gelöst / tatsächlich geliefert | Extern bestanden / alle Starts bzw. automatisch freigegeben **und** extern bestanden / alle Starts |
| Prüfbarkeit / Evidence-Vollständigkeit | Extern entscheidbar bzw. stufengerecht vollständig belegt / alle Starts |
| Fehleranteil unter Freigaben (`false_approvals`) | B / (A+B) – die Leitfrage „Wie viele geprüfte Freigaben waren falsch?“ |
| Fehlannahme- / mögliche Fehlablehnungsrate | B / (B+D) bzw. C / (A+C) innerhalb der binär entschiedenen Fälle |
| First Pass / Reparaturerfolg | Bestätigte Lieferungen ohne Reparatur / alle Starts bzw. bestätigte Lieferungen nach Reparatur / Starts mit Reparatur |
| Regression / Testqualität | Kandidaten mit rotem `PASS_TO_PASS` / vollständig geprüfte Kandidaten; wirksame Tester-Tests nach B4.5 / auswertbare Testsätze |
| Menschlicher Klärungsbedarf | Starts mit mindestens einer Eskalation / alle Starts; tatsächliche Eingriffe separat zählen |
| Aufwand | Tokens je Rolle; gesamte Kosten und gesamte Wandzeit **aller** Starts inklusive Fehlschläge jeweils / bestätigte Lieferungen; Infrastruktur separat |

Immer absolute Zahlen und Nenner berichten. Nenner null oder unbekannte Gesamtkosten → nicht bestimmbar. Beispiel für den Auswerter: A=6, B=2, C=1, D=2 ergibt 2/8 falsche Freigaben, aber 2/4 Fehlannahmen. Ein zusätzlicher Start ohne Kandidat senkt die Lieferquote auf 6/12, ändert aber keine der beiden Fehlerquoten. Dies sind Testdaten, keine Messwerte.

## 5. Ausbau und faire Vergleiche

| Suite | Geplanter Umfang | Anlass und Entscheidung |
|---|---|---|
| Smoke | 5 Lite, heutige Fabrik, je ein Lauf | Nach größeren Änderungen; Prüfweg nachweisen, keine Modellrangfolge |
| Regression | 20 feste Aufgaben, z. B. 10 Lite + 10 [Verified](https://huggingface.co/datasets/princeton-nlp/SWE-bench_Verified), dedupliziert | Wiederholt gegen letzten freigegebenen Stand; jeden neu roten Fall untersuchen |
| Standard | 50 verschiedene Aufgaben: 10 Lite, 10 [Multilingual](https://swe-agent-bench.github.io/multilingual.html), 15 [Pro V2](https://huggingface.co/datasets/ScaleAI/SWE-bench_Pro) **ohne Hard**, 5 Hard, 5 [Live](https://github.com/microsoft/SWE-bench-Live), 5 eigene Kontrollen | Architektur- oder Modellvergleich; Quellen und eigene Kontrollen getrennt ausweisen |
| Challenge / Extended | Ziel 51 Hard bzw. 250 validierte Aufgaben | Erst bei gesichertem Budget und geeigneten Daten für Grenz- bzw. Releaseprüfung |

Umfänge sind Planwerte aus der Vorlage. Verfügbarkeit, Version, Lizenz und [Pro-Harness](https://github.com/scaleapi/SWE-bench_Pro-os) vor dem Import prüfen. Pro und Live brauchen eigene validierte Auswertungsregeln, keine unterstellte Lite-Kompatibilität. [Terminal-Bench](https://www.tbench.ai/) später als separate Systemprüfung. Eigene Fälle etwa zu API-Kompatibilität, Datenmigration, Refactoring, Folgeauftrag und widersprüchlichen Pflichten; bei letzterem ist kontrollierte Eskalation das Soll, keine Merge-Quote.

- **Vergleichsbestand schützen:** Nach Repo, Issue und Aufgabenfamilie deduplizieren. Überschneidungen zwischen Suiten kennzeichnen, nie doppelt zählen. Bereits zum Nachbessern genutzte Familien nicht als ungesehen berichten. Neuere Live-Aufgaben mit festem Stichtag separat zurückhalten. Schwierigkeit vorab etwa nach betroffenen Komponenten und Sprachgrenzen festlegen, nicht nach Modellresultat.
- **Nur einen Faktor ändern:** Zuerst heutige Fabrik gegen ein geändertes Rollenmodell, später separat gegen einen Einzelagenten oder reduzierte Rollenkombinationen nach eigener Freigabe. Gleiches Gesamtbudget, Kontextrechte, Basis, Ticket und Prüfverfahren; effektive Rollen-Untergrenzen kontrollieren. Für den Zusatznutzen des Reviews dieselben eingefrorenen Gate-Pässe verwenden. Kein neues Review im Produktivpfad.
- **Gepaart messen:** Reihenfolge A/B und B/A abwechseln, für Standard drei getrennte Wiederholungen mit frischem Kontext vorsehen. Keine beste Wiederholung auswählen. Differenzen mit 95-%-Intervallen durch gepaartes Resampling ganzer Aufgabenfamilien berichten. Vorher Mindestgewinn, maximal tolerierbare Fehlfreigaben, Mehrkosten und Laufzeit festlegen. Bei unklarer Datenlage kein Wechsel.
- **Budget:** Aufgaben × Profile × Wiederholungen × vorab kalkulierter Preis je Start. Smoke = 5 Starts; Standard mit zwei Profilen = 300 Starts, bei angenommenen 1,50 € also 450 € zuzüglich Infrastruktur. Kein gemessener Preis. Standard-CI: 0 Modellkosten. Pro Serie separates Operator-GO und anbieterseitiges Gesamtlimit; bei unbekannten Kosten, Modellwechsel oder ausgeschöpftem Budget stoppen. Pilot nicht in die Vergleichsserie einrechnen.

**Nächster Auftrag:** Die fünf Kandidaten auf Nutzungsrechte, Ticketinhalt und interne pytest-Eignung prüfen und B2 extern nachweisen. Bei späterer Umsetzung zuerst NATS-freie Tests mit kleinen lokalen Beispielen für Import, Trennung, Negativfälle, Hashbindung und Kennzahlen schreiben. Bestehende [Qualitätsauswertung](../../../scripts/quality/report.py) nutzen, wo die Semantik passt. Erst danach externe Adapter und Bericht ergänzen. `mise run lint`, `mise run typecheck`, `mise run test` und bei Pipeline-Bezug `mise run test:all` prüfen. `bench:stream` bleibt der separate JetStream-Lasttest; die verfügbaren Pilot-Tasks stehen im Betriebsleitfaden.
