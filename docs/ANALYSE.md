# Kritische Projektbewertung: NATSForge

13. Dezember 2026 · Commit `268d23a` · Strategiekatalog v3 · Qualitätskatalog v4

[Dokumentation](README.md) · [Prüfverfahren und Modellvergleich](QUALITY.md) · [Betriebsgrenzen](THREAT-MODEL.md)

**79/100 Punkte für den lokalen Einzelplatzbetrieb mit verantwortlichem Operator.**
NATSForge kann gut belegen, welchen Änderungsstand es geprüft und freigegeben hat.
Wie oft echte Modelle den Auftrag vollständig erfüllen und was eine korrekte
Lieferung kostet, ist dagegen offen. Für überschaubare Aufgaben in vertrauten
Projekten empfiehlt sich ein beaufsichtigter Pilot mit manueller Prüfung vor
Apply. Die Bewertung ist keine Freigabe für unbeaufsichtigten oder Mehrbenutzerbetrieb.

## Bewertung nach Funktionsblöcken

Die Punkte sind technische Einschätzungen auf einer Skala von 1 bis 100. Sie
berücksichtigen Funktion, Robustheit, Wartbarkeit und verfügbare Nachweise.
Das gewichtete Mittel ist **78,57**, gerundet **79**. Weder die Gesamtnote noch
die 47 Punkte für die Nachweislage sind Erfolgsquoten.

| Funktionsblock | Punkte | Gewicht | Ausschlaggebender Befund |
|---|---:|---:|---|
| Architektur und Modularisierung | 84 | 8 % | Gemeinsamer `RunSpec` für drei Startwege. Die Pipeline verteilt Zustand und Übergänge über mehrere Mixins, Dateien und Events. |
| Triage und Klassifikation | 83 | 7 % | Deterministischer Preflight und regelbasierte Budgets. Keine gemessene Fehlklassifikationsrate der Modelle. |
| Research und Planung | 75 | 5 % | Planabschnitte und Übereinstimmung mit der Triage werden geprüft, fachliche Vollständigkeit und Quellenqualität nicht zuverlässig. |
| Tester und Testverträge | 86 | 8 % | Der Python-Standard verlangt einen belegten Testfehler. Explizite Testverträge können bereits Konfigurationsfehler als RED zählen. |
| Builder und Reparaturen | 80 | 6 % | Begrenzte Versuche mit erneuter Prüfung. Fachlicher Mehrwert und Kosten der Reparaturen sind offen. |
| Deterministisches Gate und Changesets | 91 | 9 % | Abgleich von Testlauf, Dateizustand, Hashes und ggf. Tester-Lock. Nicht getestetes Verhalten bleibt offen. |
| Abnahmekriterien und Reviewer | 71 | 10 % | Urteil an Vertrag und Changeset gebunden. Zeilenumbrüche statt fachlicher Grenzen bestimmen die Freitextkriterien. |
| JetStream, Events und Worker | 84 | 7 % | Replay und Deduplizierung sind getestet. Retention kann offene Aufgaben betreffen; ein Replay ersetzt keine lokalen Artefakte. |
| Checkpoints, Recovery und Apply | 91 | 9 % | Gebundene Eingaben, Konfliktprüfung und journalgestützte Wiederherstellung. Ein Abbruch während einer Schreibstufe kann manuelle Arbeit erfordern. |
| Monitor und Bedienkonzept | 81 | 6 % | Ereignisbasierte Anzeige und begründete Entscheidungen. Die Demo-Beschriftung weckt falsche Erwartungen. Keine visuelle Browserabnahme. |
| Tests, CI und Qualitätssicherung | 94 | 7 % | Breite automatisierte Prüfungen einschließlich Prozessabbrüchen und echtem JetStream. Zwei Go-Szenarien blieben offen. |
| Sicherheit und Isolation | 54 | 6 % | Dokumentierte Prozessregeln, aber keine vollständige Host-Isolation der Agenten und keine authentifizierte Evidence-Kette. |
| Dokumentation und Betrieb | 78 | 3 % | Gute Betriebsanleitungen. Am bewerteten Stand wichen Aussagen zu Demo und Review-Kontext vom Code ab. |
| Nachweis realer Ergebnisqualität | 47 | 9 % | Unabhängige Kontrollen sind reproduzierbar. Eine vergleichbare Serie echter Modellläufe fehlt. |

**Strategien im Vergleich.** Die folgenden Einschätzungen betreffen die technische
Reife der Abläufe und gehen nicht ein zweites Mal in die Gesamtnote ein.

| Ablauf | Punkte | Aussagegrenze |
|---|---:|---|
| `implement` | 87 | Umfassendste Prüfkette, aber abhängig von der Aussagekraft der Tests. |
| `refactor` | 81 | Die grüne Baseline belegt nur das Verhalten, das die Bestandssuite erfasst. |
| `docs` | 78 | Die Pfadprüfung bewertet nicht den Wahrheitsgehalt der Texte. |
| `test-only` | 73 | RED belegt nicht, dass die Tests eine korrekte Lösung akzeptieren. |
| `research-only` | 69 | Vorhandene und unveränderte Artefakte sind kein Nachweis richtiger Schlussfolgerungen. |
| `reject` | 90 | Definierter Abbruch ohne ausführbare Stufen. |
| `auto` | 80 | Auswahlmodus, keine eigene Strategie. Die Trefferquote bleibt zu messen. |

## Prüfstand und Aussagekraft

Geprüft in einer separaten Linux-aarch64-Kopie mit Python 3.11.18 und nativem
NATS Server 2.15.3. Kein Modellaufruf, kein Host-Monitor, kein Dauerlasttest.

| Prüfung | Ergebnis |
|---|---|
| `mise run lint`, `mise run typecheck` | Ruff ohne Befund, mypy ohne Fehler in 81 Quelldateien |
| `mise run coverage` | 1.369 bestanden, 2 Go-Szenarien mangels Go übersprungen; 90,06 % Zeilenabdeckung |
| Abdeckung je Bereich | Agenten 89,8 %, Events 91,6 %, Monitor 90,4 %, Orchestrator 89,9 % |
| `scripts/check_ratchets.py` mit Coverage-Bericht | Größen- und Abdeckungsgrenzen bestanden |
| `mise run test:integration` | 174 mit isoliertem JetStream bestanden; zusammen 1.543 bestandene Tests |
| `mise exec -- python -m scripts.quality controls --full` | 30/30 Referenzen angenommen, 243/243 fehlerhafte Varianten abgelehnt; Prüfsumme wie in der [Kalibrierung v4](QUALITY.md#kalibrierung-von-version-4-13-dezember-2026) |
| Deterministischer Preflight | 30/30 Katalogaufgaben zugelassen. Die anschließende Modellklassifikation wurde nicht ausgeführt. |

Die Kontrollen prüfen den **unabhängigen Auswerter** an bekannten Varianten,
nicht die Fehlerquote des Live-Reviewers. Die [Lastmessungen](RETENTION.md)
stammen aus separaten Versuchen. Die optimierte Linux-Referenz ersetzt keine
Abnahme auf dem vorgesehenen Mac Studio.

## Drei reproduzierte Befunde

### 1. Eine Ticketzeile ist nicht unbedingt eine Anforderung

Für jedes Ticket aus [Katalog v4](../scripts/quality/catalog.py) wurde mit
[`contract_for`](../orchestrator/acceptance.py) der Vertrag für die erwartete
Strategie erzeugt. Die Tabelle vergleicht seine Kriterien mit den separaten
fachlichen Prüfungen in `case.criteria`. Output-Strategien haben keinen Merge-Vertrag.

| Strategie | Tickets | Kriterien im Vertrag | Kriterien der unabhängigen Prüfung |
|---|---:|---:|---:|
| `implement` | 6 | 6 | 30 |
| `refactor` | 6 | 6 | 24 |
| `docs` | 6 | 6 | 24 |
| **Summe** | **18** | **18** | **78** |

Alle 18 Tickets stehen jeweils in einer Zeile. Der Reviewer kann die einzelnen
Teilanforderungen lesen, aber pro Ticket nur einen gemeinsamen Status melden.
Das belegt keine 60 übersehenen Anforderungen. Umgekehrt entstehen beim
[Go-Beispiel](../examples/go-invaders.md) 27 Pflichtkriterien, darunter sechs
Überschriften und eine ausdrücklich optionale Erweiterung.
**Heute:** [eine Anforderung pro Zeile](TARGET-CONTRACT.md#ticket-formulieren)
und optionale Wünsche nur im strukturierten Block angeben.

### 2. `demo` verhindert keinen Modellaufruf

Mit echtem JetStream, gültigem Gate und Abnahmevertrag wurde die Funktion
`_ask_review` durch ein Testdouble ersetzt. Ohne konfigurierte Reviewer-Berechtigung
meldete der [Reviewer](../agents/reviewer.py) `unavailable`. Bei simulierter
Berechtigung rief er trotz `demo` das Testdouble auf. Das prüft die Auswahl des
Live-Pfads, nicht die Erreichbarkeit oder Abrechnung eines Anbieters.
**Heute:** Für modellfreie Versuche den [vollständigen Fake-Aufruf](../README.md#3-testlauf-ohne-ki) verwenden.

### 3. Derselbe pytest-Fehler kann zwei RED-Entscheidungen auslösen

Ein temporäres Python-Ziel enthielt einen neuen Test und eine `pytest.ini` mit
`addopts = --unknown-project-setting`. pytest brach jeweils mit Exit 4 vor der
Testausführung ab. Der eingebaute Vertrag verweigerte RED. Mit der
[Pomodoro-Konfiguration](../examples/pomodoro/factory.toml) zählte Exit 4 als RED,
weil dort nur 0 und 5 ausgeschlossen sind. Dies betrifft den Tester vor dem Build
und die Lieferung bei `test-only`, **nicht** das finale Gate.
**Heute:** Den [Testvertrag](TARGET-CONTRACT.md#eingebauter-python-vertrag)
vor dem nächsten Auftrag prüfen. Bestehende Aufträge nicht umkonfigurieren.

## Empfohlene Reihenfolge

1. **Abnahme und Bedienung klären.** Kriterien mit dem Operator prüfen, Demo-Beschriftung und tatsächliches Verhalten in Einklang bringen, RED-Regeln der Beispielprojekte überprüfen. Die Dokumentation erklärt das bestehende Verhalten; sie ändert es nicht.
2. **Lieferqualität messen.** Nach separater Freigabe und festem Kostenlimit den [Modellvergleich](QUALITY.md#modellvergleich-offline-vorbereiten) mit 20 Pilotläufen beginnen. Fehlfreigaben einzeln untersuchen. Erst nach erneuter Entscheidung 180 neue Läufe durchführen. Pilot und Hauptserie getrennt auswerten.
3. **Zielwerte vorab festlegen.** Vorschläge: mindestens 75 % erfolgreiche und fachlich akzeptierte Lieferungen unter allen Starts, mindestens 85 % fachliche Akzeptanz unter prüfbaren Ergebnissen, unter 10 % ungeprüfte Ergebnisse und unter 5 % Fehlfreigaben unter geprüften Freigaben. Zusätzlich Erstversuch, Reparaturaufwand, Klassifikationsfehler und Kosten je korrekter Lieferung ausweisen. Kleine Stichproben mit Nenner und Unsicherheit berichten.
4. **Betriebsgrenzen prüfen.** Zielhardware, Dauerbetrieb und realistische Mehrdatei- und Folgeaufträge vor einer Ausweitung des Einsatzes testen. Bis dahin haben diese Nachweise Vorrang vor zusätzlichen Rollen, Strategien oder Monitorfunktionen.
