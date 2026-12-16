# Unabhängige Qualitätssicherung · Offline-Kalibrierung 1

14.12.2026 · [Plan](superpowers/plans/2026-12-14-unabhaengige-qualitaetssicherung.md) · [Qualitätskatalog v4](QUALITY.md) · [Vertrauensgrenzen](THREAT-MODEL.md)

**Was findet ein zusätzlicher Verhaltenstest hinter dem Gate?** Auf den fest eingebauten Beispielen erkennen die neuen Proben 24 von 99 absichtlich fehlerhaften Gate-Pässen. 75 bleiben unerkannt. Keine der 18 korrekten Referenzen scheitert. Das ist eine Gegenprobe für den Prüfaufbau, **keine Fehlfreigabequote der Fabrik und kein Vergleich echter Reviewer**.

**Aktualisierung 16.12.2026:** Nach dem dokumentierten Offline-Lauf hat der Operator die verbindliche Zweiteilung ausdrücklich freigegeben. [Split Review v1](superpowers/specs/2026-12-16-split-review-v1.md) beschreibt den jetzt umgesetzten Freigabepfad. Die folgenden Kalibrierungszahlen und historischen offenen Abnahmen sind kein Nachweis eines Modell-Zusatznutzens; das Offline-Bündel selbst erteilt weiterhin keine Produktionsfreigabe.

## Wiederholen

Nur die im Projekt hinterlegten vertrauenswürdigen Kontrollen verwenden. Der Prozessmodus führt Tests mit Benutzerrechten aus. Die folgenden Befehle brauchen Python 3.11, die Projektabhängigkeiten und Git, aber weder Provider noch JetStream. Sie ändern keine Freigabe und starten keine Pipeline. Berichte und Antwortschlüssel außerhalb aller Agenten-Worktrees halten.

```bash
out="$(mktemp -d)"
mise exec -- python -m scripts.quality review-controls > "$out/gate.json"
mise exec -- python -m scripts.quality review-controls > "$out/repeat.json"
cmp "$out/gate.json" "$out/repeat.json"
shasum -a 256 "$out/gate.json"
# Auf dem unten beschriebenen Stand; bei Abweichungen erst die Ursache prüfen.
mise exec -- python -m scripts.quality review-trial "$out/gate.json" \
  --sha256 0c62ba67231fe808f49f202d97727b73ba77d8168e7e2e87d4c42d6f9c78682e \
  --plan "$out/operator.json" > "$out/trial.json"
```

`--plan` ist optional und überschreibt keine vorhandene Datei. Die erwartete **Datei**-Prüfsumme schützt vor versehentlich vertauschten Berichten, authentifiziert aber keinen Herausgeber. Für andere Python-Versionen oder geänderte Kontrollen die neue Summe erst nach Prüfung separat festhalten. Interne kanonische JSON-Hashes sind nicht die Prüfsummen formatierter Dateien.

## QS-0 · Welche Kandidaten erreichen das Review?

[review-controls](../scripts/quality/review_gate.py) legt für jede Variante ein eigenes temporäres Testprojekt an. Bei `implement` gelten tatsächlich fehlgeschlagene neue Tests am Ausgangsstand und ein Tester-Lock, bei `refactor` eine grüne Baseline und geschützte Bestandstests. `docs` verwendet den ursprünglichen Pfadvertrag. Der vor dem Test aufgezeichnete Changeset ersetzt den Builder-Event **nur lokal für diese Messung**. Die Nachprüfung erfolgt über dieselbe `evaluate_worktree`-Funktion wie im [Verifier](../agents/verifier.py). Die Testkommandos laufen wirklich. Es gibt keine Modellprozesse, keine JetStream-Ereignisse, kein Receipt und kein Apply.

| Strategie | Kandidaten | Vor Gate gestoppt | Gate abgelehnt | Gate grün: korrekt | Gate grün: v4-Fehler | Gate grün: technischer Fehler |
|---|---:|---:|---:|---:|---:|---:|
| `implement` | 60 | 12 | 21 | 6 | 15 | 6 |
| `refactor` | 42 | 0 | 6 | 6 | 30 | 6 |
| `docs` | 60 | 0 | 6 | 6 | 42 | 0 |
| **Gesamt** | **162** | **12** | **33** | **18** | **87** | **12** |

Die 132 v4-Negativkontrollen der Merge-Aufgaben bleiben unverändert. Zusätzlich gibt es zwölf technische Negativkontrollen mit identischem Verhalten: Produktcode versucht entgegen der Standardbibliotheksvorgabe einen optionalen `pytest`-Import. Der AST-Abgleich erkennt genau diese Fehlerklasse, nicht beliebige Abhängigkeiten. `not_reached` bedeutet fehlende Testdatei oder fehlender RED-Nachweis, nicht Gate-Ablehnung. Die Infrastruktur bricht bei unvollständiger Prüfung ab. Bei `search` etwa scheitert `ordinary` an den eingereichten Tests, während `boundary` mit falschem Verhalten für die leere Suchanfrage bis zum Review gelangt.

## QS-1 · Was ist einzeln prüfbar?

`gate.json` enthält in `tables` für alle 18 Tickets die ursprüngliche Bindung, ein **nicht bestätigtes** `acceptance-v1`-Ticket (`proposal`), dessen eigenen Vertragshash und die Zuordnung der 135 vorgeschlagenen Kriterien zu wörtlichen Ticketstellen (`sources`). Alle 78 v4-Prüfkriterien haben eine Zeile in `mapping` mit Prüfmethode, zugehörigen IDs, Annahmen und positiven und negativen Varianten. `manual` nennt nicht durch die v4-Zuordnung abgedeckte Punkte. Eine Sammelprüfung rechtfertigt nicht automatisch ein positives Einzelurteil über alle zugeordneten IDs.

Beispiel: Die v4-Suchprüfung fasst Unicode, Reihenfolge und Duplikate zusammen. Der [Vertragsentwurf](../scripts/quality/review_cases.py) trennt diese Aussagen; die Prüfung der leeren Suchanfrage ist eine weitere ID. Pflichtstatus und Pfadgrenzen werden mit `contract_for` geprüft. Es gibt keine automatische Umformulierung fremder Tickets. Erst nach fachlicher Bestätigung darf ein Vorschlag als **neuer** Auftrag eingereicht werden.

## QS-2/3 · Proben und Probelauf

[Unabhängige Szenarien](../scripts/quality/review_scenarios.py) prüfen auf separaten Kopien einen Randfall und Eingabeveränderungen bei `implement`, leere Listen und die erwartete Ausnahme bei `refactor` sowie die exakt dokumentierte Beispielzeile bei `docs`. Dafür wird der fest vorgegebene Beispielaufruf gegen die unveränderte CLI ausgeführt, niemals Shelltext aus dem Dokument. Die Szenarien sind sichtbar und zur Entwicklung bestimmt. Sie sind **kein zurückgehaltener Testsatz**.

Der [Versuchsplan](../scripts/quality/review_experiment.py) enthält 117 Kandidaten × 4 Varianten × 3 Wiederholungen = 1.404 simulierte Entscheidungen in wechselnder Reihenfolge. A verwendet die Originalanforderung, B den Entwurf, C zusätzlich die Proben, D zwei getrennte Urteile mit denselben Proben. Das Turn-Budget von 40 wird in D 20/20 aufgeteilt. Die zufällige Leistung eines Modells wird **nicht** simuliert: das Testdouble meldet immer `passed`, alle Kriterien `VERIFIED` und keinerlei Findings. Eine Wiederholung schafft hier keine neue Beobachtung. Die folgende Tabelle zählt daher jeden Kandidaten nur einmal.

| Strategie | Fehler nach Gate | Durch zusätzliche Probe erkannt | Weiterhin unentdeckt |
|---|---:|---:|---:|
| `implement` | 21 | 12 | 9 |
| `refactor` | 36 | 6 | 30 |
| `docs` | 42 | 6 | 36 |
| **Gesamt** | **99** | **24** | **75** |

`trial.json` zählt dagegen alle Wiederholungen: `false_acceptance` ist in A/B `[297,297]`, in C/D `[225,297]`. `false_approvals` bezieht sich nur auf positive Entscheidungen. `correct_pass`, `false_rejection`, `needs_human` und `unavailable` verhindern, dass bloßes Sperren als Erfolg gilt. `precision` und `recall` beziehen sich nur auf zugeordnete Reviewer-Findings, nicht die zusätzlichen Proben. `[0,0]` ist undefiniert. `counterexamples` nennt die fälschlich positiv bewerteten Varianten und Wiederholungen. Kosten und Tokens sind null.

Die simulierten Urteile sind an Perspektive, Task, Prüfrunde, Versionsstand, Basis, Changeset, Vertrag und lokale Gate-Referenz gebunden. Die Schattenentscheidung prüft die Belegreferenzen gegen die vom Auswerter erzeugten Beobachtungen. Fehlende, alte oder vertauschte Urteile ergeben `unavailable`, eine nachweislich verletzte Pflicht `rejected`, ein fachliches `NOT_VERIFIED` ohne Ablehnung `needs_human`. Diese Funktion trifft **keine** Produktionsentscheidung. Die Gate-Referenz im Plan ist kein Live-Event. `operator.json` enthält sowohl `schedule` als auch den separaten Lösungsschlüssel `answers` und darf nicht an Reviewer gehen.

## Reproduktionsstand und nächste Entscheidung

Arbeitsstand auf `e962a7d` mit dieser Erweiterung, Linux aarch64, Python 3.11.18. Die beiden bisherigen v4-Berichte und die drei neuen Dateien waren bei je zwei Durchläufen bytegleich.

| Datei | SHA-256 |
|---|---|
| v4-Pilot | `b9db6f9a3ba583ec5ae765bcb1d5e6a402e2ed844f0c7638f88456e6de06f855` |
| v4-Vollkontrolle | `4005ba61076fccb08da5f5e06851a5e1c90ce084015643758a3600f4e30f918e` |
| `gate.json` | `0c62ba67231fe808f49f202d97727b73ba77d8168e7e2e87d4c42d6f9c78682e` |
| `operator.json` | `8d4018f7fc17540344b74570caecd6fa9344bf2bb8305f30af5474510b797171` |
| `trial.json` | `261bbd9822d9d7df3630ee1bdc93b85f2e94ef67ffdb29639d656609a897cca8` |

**Vor einer Modellserie:** Zwei unabhängige Personen müssen strittige Sollurteile und Vertragsentwürfe prüfen. Andere, ungesehene Aufgabenfamilien getrennt reservieren. Als Vorschlag für D gegenüber C vorab vereinbaren: mindestens fünf Prozentpunkte weniger Fehlannahmen, höchstens zwei Prozentpunkte mehr Fehlablehnungen und Eskalationen jeweils, höchstens 20 % Mehrkosten und 25 % zusätzliche Wandzeit. Keine Umstellung bei unklaren gepaarten Unsicherheitsintervallen auf Familienebene. Diese Schwellen sind nicht abgenommen. Separates Operator-GO, feste Modellversion, Effort und anbieterseitiges Kostenlimit fehlen; der Offline-Plan hat ein Limit von 0 USD.

**Vor QS-4:** Keine Doppelprüfung im Freigabepfad ohne belegten Zusatznutzen. Geschützte Ausführung und Nachweisquelle, versionierte Spezifikation und Threat-Model-Eintrag, Replay-/Resume-/Apply-Nachweise und gesonderte Freigabe sind weiterhin erforderlich. Die Daten hier rechtfertigen weder Live-Betrieb noch die Auswahl einer Review-Variante.

## Gesamten Offline-Prüfstand einfrieren (Bündel v1)

Statt Einzelbefehle und Prüfsummen von Hand zu koordinieren, führt der neue
Bündelbefehl Pilot, Vollkontrolle, Gate-Kalibrierung, Versuchsplan und
Testdouble-Auswertung **je zweimal** aus. Er benötigt keine Modellschlüssel
und startet keine Pipeline. Je nach Rechner dauert das mehrere Minuten.

```bash
# Das Zielverzeichnis darf noch nicht existieren und muss außerhalb von
# Agenten-Worktrees liegen. Der Elternordner darf bereits existieren.
mise exec -- python -m scripts.quality review-freeze /tmp/natsforge-qs-bundle
mise exec -- python -m scripts.quality review-verify /tmp/natsforge-qs-bundle
sha256sum /tmp/natsforge-qs-bundle/manifest.json
```

Das Manifest enthält den Git-Commit **und die tatsächlichen Quell-Dateihashes**,
Python-/Plattformversionen sowie die Prüfsummen aller fünf Berichte. Dadurch ist
auch ein uncommitteter Arbeitsstand nachvollziehbar. Beide Berichtkopien bleiben
erhalten. Bei Abweichung oder Quelldrift wird kein Abschlussmanifest geschrieben;
die vorhandenen Dateien dienen ausschließlich der Diagnose. Ein erneuter Versuch
braucht ein neues Zielverzeichnis.

**Erfolgreiche Reproduktion ist keine Freigabe.** Das Manifest enthält immer
`production_ready: false` und die offenen Voraussetzungen. `review-verify`
bestätigt nur Integrität, nicht Herkunft oder fachliche Richtigkeit. Die
Manifest-Prüfsumme separat archivieren. Das gesamte Bündel, insbesondere der
Lösungsschlüssel in `operator.json`, darf nicht in Reviewer-Kontexte gelangen.
Siehe [Dateivertrag und Grenzen](superpowers/specs/2026-12-16-review-calibration-bundle.md).

### Noch erforderliche Abnahmen

**Historischer Stand vor dem anschließenden Operator-GO zur Zweiteilung.** Der aktuelle Produktionsvertrag und seine abgeschlossenen Tests stehen in [Split Review v1](superpowers/specs/2026-12-16-split-review-v1.md). Offene empirische Nachweise werden durch das GO nicht zu bestandenen Experimenten.

| Paket | Automatisiert vorhanden | Nicht durch Code ersetzbar / noch offen |
|---|---|---|
| QS-0 | doppelte Kontrollausführung, Quell- und Berichtshashes, Zuordnung der 78 Katalogkriterien, technische Negativkontrollen und echte Gate-Charakterisierung | zwei unabhängige Bewertungen strittiger Sollurteile; ungesehene Aufgabenfamilien reservieren |
| QS-1 | 135 atomare Kriterienvorschläge mit Originalbezug und Vertragsbindung | Auftraggeber bestätigt die neuen Ticketversionen |
| QS-2 | Entwicklungsproben auf separaten temporären Kopien; positive/negative Kontrollen und gebundene Schattenbelege | geschützte Ausführung für fremden Code; vertrauenswürdige Nachweisquelle und zurückgehaltene Fälle |
| QS-3 | ausgeglichener A–D-Plan, drei Wiederholungen, gleiche Turn-Budgets, Urteilsaggregation und Testdouble-Auswertung | Schwellen und Kosten abnehmen; echte Modellserie mit fixiertem Modell; gepaarte Unsicherheitsauswertung auf Familienebene |
| QS-4 | bestehende Produktionsfreigabe bleibt unverändert und fail-closed | Variante anhand des Vergleichs auswählen; erst danach Produktionsprotokoll, Referenzkette, Replay/Resume/Apply-Tests, Beobachtungsphase und Aktivierungs-GO |

Die Entwicklungsproben und immer positiven Testdoubles sind **kein Ersatz** für
die offenen Nachweise. Insbesondere darf aus einer grünen Offline-Suite keine
Zweiteilung im produktiven Freigabepfad abgeleitet werden. Der Plan verlangt bei
fehlenden Grundlagen einen Stopp; dieses Bündel macht den Stopp nachvollziehbar.

### Wiederholung vom 16.12.2026

Der neue Bündelbefehl wurde vollständig ausgeführt und anschließend mit
`review-verify` geprüft: alle fünf Berichtpaare sind bytegleich.
Python 3.11.18, Linux aarch64; Basiscommit `22a3ff0` mit lokalen Änderungen.
Die tatsächlichen Quell-Dateihashes stehen im Manifest, nicht nur der Commit.

- 18 Merge-Aufgaben, 78 zugeordnete Katalogkriterien.
- 162 Kandidaten: 12 erreichen das Gate nicht, 33 werden abgelehnt,
  117 bestehen; davon sind 99 absichtlich fehlerhaft.
- 1.404 simulierte Entscheidungen. In C und D jeweils 225/297
  Fehlannahmen über alle Wiederholungen; **kein gemessener Modellvergleich**.
- Manifest-SHA-256:
  `83b879d536e08e6c934887925e8bb11460965a7292329f34791738011c6c9882`.

| Bericht (jeweils beide Kopien) | Datei-SHA-256 |
|---|---|
| `full.json` | `4005ba61076fccb08da5f5e06851a5e1c90ce084015643758a3600f4e30f918e` |
| `gate.json` | `0c62ba67231fe808f49f202d97727b73ba77d8168e7e2e87d4c42d6f9c78682e` |
| `operator.json` | `e7b8f1921e3af3f06f942c0d884c7608cd48da095b72df05bd89f558c1d293b9` |
| `pilot.json` | `b9db6f9a3ba583ec5ae765bcb1d5e6a402e2ed844f0c7638f88456e6de06f855` |
| `trial.json` | `261bbd9822d9d7df3630ee1bdc93b85f2e94ef67ffdb29639d656609a897cca8` |

Die Bündeldateien dieses lokalen Laufs liegen unter
`/tmp/natsforge-qs-results/calibration/`; dieses temporäre Verzeichnis ist kein
dauerhaftes Archiv und wird nicht eingecheckt. Vor einer späteren Verwendung
extern sichern. Die einheitliche Serialisierung des Bündelbefehls kann andere
Dateiprüfsummen als die bisherigen Einzelbefehle erzeugen.

Prüfungen des Arbeitsstands: `mise run lint`, `mise run typecheck`,
`mise run test` (1.570 bestanden, 2 übersprungen, 177 Integrationstests nicht
gewählt) und Größen-Ratchets erfolgreich. Die 17 neuen Bündeltests sind darin
enthalten. Keine Live-Modelle, kein Apply und keine verbindliche QS-4-Änderung.
