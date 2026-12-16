# Selbstheilung mit begrenzten Versuchen und dokumentiertem Abschluss

**Stand:** 16.12.2026 · **Status:** [Recovery v2](../specs/2026-12-16-recovery-v2.md) für neue Aufträge umgesetzt. Keine Betriebsfreigabe.

**Umsetzung:** A–C und die Offline-Prüfungen aus D sind implementiert. Die bestehende
abbrechbare Providerwartezeit von 0,1–0,5 Sekunden bleibt unverändert. Für
[Umstellung und Beispielbericht](../../OPERATIONS.md#recovery-v2) gilt Auftragsversion 4.
Der Vergleich mit echten Modellläufen steht bis zum Operator-GO aus.

**Ziel:** Die Fabrik soll einen behebbaren Fehler selbst untersuchen, eine passende Korrektur versuchen und deren Wirkung unabhängig prüfen. Wenn sie nicht weiterkommt, soll der nächste Mensch ohne Rekonstruktion des gesamten Logs wissen: Was ist belegt? Was wurde versucht? Warum ist jetzt Schluss? Was ist als Nächstes zu tun?

**Beispiel:** Ein Test für eine leere Ergebnisliste schlägt fehl. Der Builder erhält den betroffenen Test und prüft zunächst den Rückgabewert. Bleibt der Fehler trotz geändertem Code bestehen, untersucht er beim nächsten zulässigen Versuch den Aufrufer statt denselben Patch zu wiederholen. Besteht danach das Gate, folgen beide Reviews. Kehrt der identische Fehler am identischen Stand zurück, endet die Reparatur sofort. Ein weiteres freies Budget ist kein Grund weiterzumachen.

## 1. Was bereits funktioniert und was fehlt

Der [Resilienzplan R0–R5](../../../resilient-plan.md) und [Recovery v1](../specs/2026-12-16-recovery-v1.md) sind die Basis. Nicht neu bauen: exklusive Task-Sperre, Reservierung vor dem Start, Frist ab Auftrag, gemeinsame Reparaturgrenze für Gate und Review, Fehlerhistorie über Resume, Provider-Fallback und Schutz des Apply. [Betriebsregeln](../../OPERATIONS.md#recovery-v1) und [Threat Model](../../THREAT-MODEL.md#bounded-recovery-v1) bleiben verbindlich.

Drei konkrete Lücken bestimmen die Reihenfolge:

1. `stages_review._completion_event()` meldet u. a. `reason` und `retryable`. Das ist noch keine Zusammenfassung der bisherigen Versuche. `pipeline._execute_owned()` kann zudem lokal mit Fehler zurückkehren, ohne eine bestätigte Completion zu haben. **Zuerst den Abschluss verlässlich machen.**
2. `stages_build._verify_attempt()` übergibt bei pytest-Exit 1 einen allgemeinen Reproduktionshinweis. `test_contract.failure_key()` berücksichtigt den Diagnosefreitext und normalisiert Zeitangaben. Andere wechselnde Logdetails können denselben Fehler unterschiedlich aussehen lassen. **Dann Diagnose und Fortschrittsprüfung verbessern.**
3. Ein zulässiger weiterer Builder erhält nicht systematisch den Unterschied zum vorigen Versuch. **Erst danach gezielte Alternativen erproben und ihren Nutzen messen.** Keine pauschale Erhöhung der Limits.

## 2. Entscheidungsregeln pro Störung

Die zuständige Stufe liefert den Befund. `orchestrator/recovery.py` entscheidet mit den bestehenden Guards, nicht das Modell. Vor **jeder** weiteren Aktion zuerst Abbruch, Besitz, Auftrag, gesperrte Dateien, frische Evidence und mögliche Seiteneffekte prüfen. Schutzgründe haben Vorrang vor einem gleichzeitig reparierbaren Fehler. Erst danach Fehlerklasse, bisherigen Verlauf, Restversuche und Restzeit bewerten.

| Befund | Selbständige Aktion | Grenze / Übergabe |
|---|---|---|
| Triage- oder Planformat ungültig | Validatorbefund an dieselbe Rolle geben | Je eine interne Korrektur; dann konkrete fehlende Angaben nennen. Keine äußere Schleife. |
| Widersprüchliche Tests, unklare Sollvorgabe | Konflikt und betroffene Stelle benennen | Unter Testvertrag v1 **keine** Tester-Korrektur. Auftraggeber klärt Soll; kein Lock-Reset. |
| Aktueller, gebundener Verifier-Reject | Nur für die bereits zugelassenen Kombinationen aus `tests`, `criterion`, `docs-scope`, Strategie und Testvertrag zum Builder zurück | Kein Rücklauf allein aufgrund von Freitext, Prozessfehler, pytest-Exit 5 oder fehlerhafter Baseline. |
| Belegter Produktfehler im Review | Nur bei `implement` und gültigem `product_finding()` den Ort und die Kriteriums-ID übergeben | Code-Pass und genau ein belegter Pflichtfehler nötig. `unavailable`, unvollständiges Paar oder ungeklärte Kriterien geben keine Reparatur frei. |
| Vorübergehende Providerstörung | Vorhandenen konfigurierten Fallback nutzen, sofern Wiederholung sicher ist | Höchstens einmal pro SDK-Aufruf, nie nach potenziell schreibendem Werkzeug. 401/403 nicht mit denselben Zugangsdaten wiederholen. |
| Prozessverlust, Doppelzustellung, fehlende Bestätigung | Auftrag, Besitz, Checkpoint und JetStream abgleichen | Nur bestätigte Meilensteine erlauben reguläres Resume. Offene Reservierung nicht neu starten. Bei offener Completion ausschließlich denselben Abschluss abgleichen. |
| Receipt, Siegel oder begonnenes Apply | Nur den bestehenden Abschluss- bzw. Journalweg nutzen | Kein Builder, kein neues Siegel zur Fehlerbehebung, kein blindes zweites Apply. Bei unklarem Zielzustand [Apply-Recovery](../../OPERATIONS.md#abgebrochenes-apply). |
| Abbruch, Integritätsverletzung oder unbekannte Ursache | Neue Arbeit unterbinden, Prozesse sicher beenden, Befund sichern | Kein automatischer Neustart, keine Reparatur der Fabrik, Umgebung oder Zugangsdaten. |

### Wann lohnt sich ein weiterer Versuch?

- **Harte Grenze:** Ein Erstversuch plus `effective_max_repairs` zusätzliche Builder. Ohne Override: `lean` 1, `standard` 2, `thorough` 3 **zusätzliche** Versuche. `--max-repairs 0` heißt nur Erstversuch. Gate und Review verbrauchen denselben Vorrat. Kein automatischer Folgeauftrag mit neuer Task-ID.
- **Zeit:** Die gebundene Gesamtfrist aus `recovery.policy()` und das Stufenlimit gelten gleichzeitig. Wartezeiten zählen mit. Vor jeder Reservierung Restzeit prüfen. Resume erneuert weder Zeit noch Zähler. Nach Fristablauf nur noch sichere Beendigung und Abgleich, keine neue fachliche Arbeit.
- **Zyklus:** Über alle bisherigen Versuche `Quelle + typisierter Befund + stabile Fehleridentität + Changeset-Hash` vergleichen. A → A und A → B → A stoppen vor dem nächsten Start. Wechselnde Laufzeiten, temporäre Pfade und Runden-IDs begründen keinen Fortschritt.
- **Scheinfortschritt:** Ein anderer Dateihash allein belegt keine Verbesserung. Vorschlag für neue Aufträge: Bleibt derselbe vollständig vergleichbare fachliche Befund nach **zwei aufeinanderfolgenden Korrekturen** bestehen, stoppen, selbst wenn irrelevante Dateien wechseln. Als Verbesserung zählt z. B. eine echte Teilmenge der fehlenden Pflichtnachweise ohne neue Fehler. Bei unvollständigen Daten keine Verbesserung behaupten; die harten Grenzen gelten immer.
- **Fortsetzung:** Vor dem nächsten Schreibzugriff Versuch dauerhaft reservieren und alte Freigaben wie bisher entwerten. Nach jeder Korrektur neues Gate, bei Erfolg neues vollständiges Review-Paar. Keine Wiederverwendung alter Teilurteile. Output-Strategien erhalten keine zusätzlichen Stufen.

## 3. Arbeitspakete in Umsetzungsreihenfolge

### A — Abschluss und Übergabe zuerst

- [x] Für `pipeline.py`, `stages_review.py`, `outcome.py`, `main.py` und `worker.py` zuerst Tests für alle Ausgänge der Tabelle unten schreiben. Vorhandenes `decide_outcome()` bleibt maßgeblich für Erfolg, Freigabe und ausstehende Entscheidung. **Der Bericht erteilt keine Rechte.**
- [x] Einen gemeinsamen, deterministischen Kurzbericht aus den vorhandenen typisierten Entscheidungen und belegten Ereignissen ableiten. Kein weiterer Modellaufruf. Auslöser und Stoppgrund separat führen, etwa „Test fehlgeschlagen“ und „Budget verbraucht“. Auch bei Erfolg nach Reparatur die behobene Störung nennen.
- [x] Für regulär beendete Versuche die bestehende `factory.task.completed`-Zustellung nutzen. Bei endgültigem Stopp `retryable=false` und erneuten Start desselben Auftrags verhindern. Keine Zwischen-Completion für interne Reparaturen. Erfolgreiche Output-Läufe nicht durch einen nichtleeren Fehlergrund entwerten.
- [x] Bei Fehlern vor Aufnahme, ausgefallenem JetStream oder unklarem Schreibzustand eine begrenzte lokale Diagnose über den verfügbaren CLI-/Worker-Kanal ausgeben. Niemals einen fremden Auftrag abschließen. Nach hartem Prozessverlust erst beim nächsten zulässigen Abgleich berichten. Ein offener oder nicht belegbarer Abschluss bleibt ausdrücklich **unbestätigt**.
- [x] Vor Cleanup prüfen, ob der Abschluss bestätigt und die Übergabe ohne zu löschende Dateien verständlich ist. Für offene Klärungen benötigte Artefakte gemäß Aufbewahrungsregeln erhalten. Keine defekten Verweise als Nachweis ausgeben.

| Fachliche Einordnung im Bericht, kein neuer Monitorstatus | Nächster Schritt |
|---|---|
| Erfolgreich, direkt oder nach Korrektur | Geprüftes Ergebnis bzw. Output nennen; Freigabe und tatsächliches Apply getrennt ausweisen. |
| Ungelöst, keine weitere zulässige Reparatur | Letzten belegten Befund und Stoppgrund nennen. Bei Bedarf konkreten Vorschlag für einen **manuell** autorisierten Folgeauftrag liefern. |
| Klärung erforderlich | Bei Triage die offene Frage und neuen Auftrag benennen. Nur ein gültig versiegeltes Review mit `needs_human` führt zum bestehenden Entscheidungsweg. |
| Abgebrochen oder aus Schutzgründen gestoppt | Anlass, letzten sicheren Stand und erforderliche Prüfung nennen. Keine Wiederaufnahmeempfehlung bei unklaren Seiteneffekten. |
| Zustellung oder Apply ungeklärt | Getrennt vom fachlichen Ergebnis kennzeichnen. Exakt benennen, was abzugleichen ist. Keine neue Arbeit aus fehlendem Ack ableiten. |

**Mindestinhalt:** Task-ID, Stufe und letzter bestätigter Meilenstein, konkreter Befund, je Versuch Maßnahme und Prüfergebnis, Verbrauch/Limit, Stoppgrund, Gate/Review/Freigabe/Apply, Verweise auf belegte Ereignisse bzw. erhaltene Artefakte, nächster Schritt mit Zuständigkeit. Fehlende Angaben als unbekannt kennzeichnen. Keine Rohlogs, Geheimnisse, Modellgedanken oder spekulativen Ursachen. Reserviert ist nicht gleich ausgeführt.

**Beispiel einer Übergabe** (fiktiv, gekürzt):

```text
Task beispiel-17 · implement · ungelöst · letzter Meilenstein: test
Gate: pytest Exit 1, tests/test_list.py::test_empty. Review nicht erreicht.
Erstversuch: Test fehlgeschlagen (Gate G1, Stand A).
Korrektur 1/2: Ergebnisliste geändert, gleicher Test fehlgeschlagen (G2, Stand B).
Korrektur 2/2: wieder Stand A, derselbe Test fehlgeschlagen (G3).
Stopp: Zyklus A → B → A; 2/2 Reparaturen verbraucht.
Keine Freigabe, kein Apply. Belege: G1, G2, G3.
Nächster Schritt: Entwickler prüft den Aufrufer für leere Listen anhand von G3.
```

**Abnahme A:** Für jedes kontrollierte Ende ist der Ausgang aus vorhandenen Nachweisen nachvollziehbar. Dieselbe Completion ergibt bei Replay denselben Bericht. Ohne bestätigte Evidence wird kein erfolgreicher Abschluss behauptet.

### B — Befund und Fortschritt belastbar machen

- [x] `agents/verifier.py`, `orchestrator/stages_build.py`, `test_contract.py` und `recovery.py`: für zulässige Fehler stabile Merkmale verwenden, z. B. geprüfte Kriteriums-ID oder vollständige Menge fehlgeschlagener pytest-Test-IDs aus strukturierter Ausgabe. Keine Reparaturberechtigung aus Logtext ableiten. Fehlt die Detailinformation, bestehenden sicheren Hinweis nutzen, keine Test-ID erraten.
- [x] Vergleichbarkeit an identischen Auftrag, Testvertrag, Umfang und Quelle binden. Diagnosehistorie begrenzen, vor Resume validieren und die bisherige Zyklenerkennung nicht abschwächen. Auch die Folge „gleicher Fehler, nur Kommentare geändert“ testen.
- [x] Vor neuen Feldern oder geänderten Stoppregeln Vertrag, Kompatibilität, `orderHash`, Checkpoint-Validierung und Threat Model festlegen. Bei inkompatiblen Änderungen nur neue Aufträge aktivieren. Kein Umschreiben historischer Evidence oder Receipts.

**Abnahme B:** Volatile Ausgaben verlängern keine Schleife. Ein tatsächlich kleinerer Restbefund erlaubt innerhalb des Budgets eine weitere Korrektur; eine Rückkehr zum früheren Fehlerzustand nicht.

### C — Den nächsten Lösungsversuch gezielt ändern

- [x] Den bestehenden Builder-Reparaturhinweis um einen kurzen Vergleich ergänzen: geprüfter Sollbezug, Fehlerort, zuletzt geänderte Produktpfade, vorheriges und aktuelles Prüfergebnis, verbleibende Versuche. Nur verifizierbare Angaben, gekürzt und als nicht vertrauenswürdige Daten abgegrenzt. Keine ungeprüften Anweisungen aus Tests oder Review weiterreichen.
- [x] Erster Rücklauf: Fehler mit eingefrorenem Testkommando nachvollziehen, kleinste passende Produktänderung vornehmen. Bei unverändertem Befund und verändertem Stand: andere begründete Ursache untersuchen, z. B. Aufrufer statt Rückgabewert. Kein zweiter Planner und kein Zusatzbudget. Gibt es keinen zulässigen neuen Ansatz, früh mit konkreter offener Frage stoppen.
- [x] `agents/harness.py`: technische Wiederholung getrennt behandeln. Bei typisiert vorübergehender Störung vor dem **bereits erlaubten** Fallback höchstens einmal kurz warten (Vorschlag: maximal 2 Sekunden, abbrechbar, innerhalb der Restzeit). Kein zusätzlicher Provideraufruf. Fehler nach Schreibwerkzeug bleiben gesperrt.

**Abnahme C:** Fakes zeigen am zweiten Reparaturauftrag den geänderten Diagnosekontext. Die Fabrik bewertet ausschließlich das frisch geprüfte Ergebnis, nicht die Selbstauskunft des Builders. Test-Lock, Auftrag, Schreibrechte und Abnahmekriterien bleiben unverändert.

### D — Ausfälle nachstellen und Nutzen nachweisen

- [x] `tests/test_recovery.py`, `test_pipeline_resume.py`, `test_pipeline_projection.py` und bestehende Worker-/Apply-Tests ergänzen. Für jeden neuen Pfad zuerst fehlschlagende Regression, dann Implementierung. Fake-Uhr und Fakes ohne Netz für die schnelle Suite.
- [x] Erfolg nach Reparatur, ausgeschöpftes Budget inklusive `0`, Zyklus über Resume, wechselnde Logs, Fristablauf während Wartezeit, Abbruch, widersprüchliche Tests, Review ohne Beleg, Providerfehler vor/nach Werkzeug, verlorenes Ack, Doppelzustellung und offenes Apply-Journal abdecken. Je Fall **Aufrufzahl, letzten sicheren Stand, Abschlussinhalt und verbotene Folgeaktionen** prüfen.
- [x] Isoliertes JetStream für Replay und Zustellungsausfälle. CLI, Worker und Monitor-Subprozess verwenden denselben `RunSpec`. Der Monitor projiziert nur vorhandene Evidence. Keine neue Rolle, Strategie, UI, Startart, Eventart oder parallele Beweisablage. Wenn bestehende Felder nicht ausreichen, Erweiterung vor Umsetzung gesondert spezifizieren und genehmigen lassen.
- [x] Je Paket `mise run lint`, `mise run typecheck`, `mise run test`; vor Freigabe zusätzlich `mise run coverage`, `mise run test:all`, Ratchets und `git diff --check`. Betriebshinweise und Abschlussbeispiele in `docs/OPERATIONS.md` aktualisieren.

**Freigabekriterien:** Im Offline-Katalog keine Budgetüberschreitung, keine Doppelstarts, keine falsche Freigabe und kein zweites Apply. Jeder kontrollierte Stopp enthält Grund und ausführbaren nächsten Schritt; jeder simulierte Nachweisverlust bleibt erkennbar. Bei Abweichung keine Aktivierung für neue Aufträge.

**Wirksamkeit:** Erst nach gesondertem Operator-GO gleiche Tickets und Modellprofile mit v1 und dem neuen Verhalten vergleichen. Pro Fehlerklasse unabhängig bestätigte Lösungen je reparaturberechtigtem Problemfall, ungelöste Fälle, unnötige Versuche, zusätzliche Laufzeit und Modellaufrufe ausweisen. Abbrüche und unbestätigte Fälle separat zählen, nicht still aus der Gesamtbilanz entfernen. Fake-Erfolge belegen die Steuerung, nicht die fachliche Lösungsquote. Bei Rücknahme keine laufenden Aufträge auf andere Regeln umstellen.
