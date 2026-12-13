# NATSForge · Testvertrag, Cleanup und fachliche Abnahme

**Stand 13.12.2026 · Basis `c5a27b5` · Status: offline umgesetzt, Modellvergleich offen, keine Betriebsfreigabe**

Grundlage: `analyse.md`, Abschnitte 4 und 8. Dieser Plan folgt auf
die Änderungen zur Auftragskonsistenz und Ergebnisqualität in `c5a27b5`.
Die vier Befunde sind durch Regressionstests abgesichert. Die Testläufe nutzen
lokale Fakes, echtes pytest, den deterministischen Verifier und isolierten JetStream.
Die auf macOS angelegte Projekt-venv blieb unangetastet: Für Linux aarch64 wurde
eine separate mise-Umgebung mit Python 3.11.18 und `requirements.txt` verwendet.

### Abnahmeprotokoll

- **P0.1/P0.2 und P1.1/P1.2:** Die vier ursprünglichen Befunde waren vor der
  Änderung in den neuen Tests sichtbar. `tests/test_pipeline_projection.py` deckt
  neben dem Scaffold das Lesen der Lieferdateien bei Resume, eine an den Hash
  gebundene Monitorentscheidung und die Ablehnung sowie Reparatur eines
  unzulässigen `docs`-Umfangs ab. Die Prüfung deckt Pfade, nicht alle denkbaren
  Formulierungen eines Tickets ab. [Testvertrag](../../TARGET-CONTRACT.md) und
  [Aufbewahrung](../../OPERATIONS.md) beschreiben die Umstellung.
- **P1.3/P1.4:** [Qualitätsbericht](../../QUALITY.md) mit reproduzierbaren
  Prüfsummen für 96 Pilot- und 272 Vollkontrollen sowie drei separaten
  Mehrdatei-Szenarien. Die neuen Kennzahlen sind implementiert. Keine Aussage über
  reale Modelle: GO, Kostenlimit und konkreter Vergleichsstand fehlen noch.
- **P2.1/P2.2:** [Linux-Messung](../../RETENTION.md) mit 13 Lastfällen und
  Vorher-Nachher-Vergleich bis 100.000 Events. Bis eine Million Events wurden
  die Zielwerte in dieser Umgebung erreicht. Zielgerät und reale Last bleiben offen.
  17 Prozessabbruchfälle einschließlich Wiederanlauf direkt vor Cleanup; bestehende
  Apply-Recovery-Tests und Verbindungsausfälle mit Retention ergänzen die Matrix.
- **Prüfungen:** Paketweise Regressionstests, abschließende gemeinsame Prüfung
  statt vollständiger Neuprüfung nach jedem Teilpaket. Ruff, mypy, 1.298 schnelle
  Tests, 89,41 % Coverage, Modulgrenzen und Größenbudgets bestanden.

## Reihenfolge und Aufwand

| Paket | Abnahmeziel | Voraussetzung | PT |
|---|---|---|---:|
| P0.1 | Im Monitor erzeugte Python-Projekte prüfen RED wie der Standard | sofort | 1–2 |
| P0.2 | Ausgaben bleiben lesbar, offene Entscheidungen ausführbar | parallel zu P0.1 | 1–2 |
| P1.1 | Das Gate lehnt Änderungen außerhalb des Dokumentationsauftrags ab | Pfadregeln festlegen | 2–4 |
| P1.2 | Die unabhängige Abnahme prüft Tests gegen die Einreichung | offline sofort möglich | 1–2 |
| P1.3 | Zwei Modellprofile mit identischen Aufgaben vergleichen | vier Korrekturen abgenommen, Budget und GO | 3–5 |
| P1.4 | Realistische Mehrdatei-Aufgaben separat kalibrieren | P1.2, Vergleichskatalog eingefroren | 4–8 |
| P2.1 | Kaltstart optimieren und unter gleichen Bedingungen messen | isolierter Testserver | 3–6 |
| P2.2 | Wiederherstellung und Aufbewahrung unter Fehlern nachweisen | P0.2, für letzte Messung P2.1 | 2–4 |

**Erster Meilenstein:** P0 nach 2–4 Personentagen. **Zweiter Meilenstein:** alle
vier reproduzierten Fehler nach insgesamt 5–10 PT ohne Modellkosten abnehmen.
**Gesamt:** 17–33 PT gemäß Analyse, ohne Wartezeiten, Modellkosten oder zusätzliche
Infrastruktur. P1.4 und P2 dürfen unabhängig von einer Modellfreigabe weiterlaufen.

## P0.1 · Einen Python-Testvertrag verwenden

**Ursache:** `monitor/scaffolding.py` schreibt einen expliziten Vertrag. Die Liste
`[0, 5]` schließt nur diese Codes von RED aus. In `orchestrator/target_contract.py`
aktiviert erst `builtin_pytest` die Prüfung des frischen Hook-Berichts. Eine längere
Ausschlussliste würde die Verträge nicht gleichwertig machen.

- [x] In `tests/test_monitor_runs.py` ein Ziel mit `scaffold_target_repo()` erzeugen
  und den geladenen Vertrag mit dem Standard ohne `factory.toml` vergleichen.
  In `tests/test_pipeline_projection.py` den vorhandenen Exit-4-Test für beide
  Projektarten und beide Strategien `test-only` und `implement` ausführen.
- [x] Für neue Python-Gerüste den eingebauten Standard nutzen, statt einen zweiten
  pytest-Vertrag zu erzeugen. Bevorzugt `factory.toml` für Python weglassen;
  Erkennung, direkte Projekterstellung und Start über das Monitorformular testen.
  Andere Stacks behalten ihre expliziten Verträge. Vorhandene Dateien nie überschreiben.
- [x] In `docs/TARGET-CONTRACT.md` die Umstellung alter Gerüste beschreiben:
  Vertrag prüfen, nur unveränderte Python-Vorlage nach Sicherung manuell entfernen,
  eigene Regeln erhalten. Keine automatische Umdeutung laufender Aufträge.

**Abnahme:** Ungültiges `addopts` → pytest 4, Pipeline 1, kein Builder, keine
lieferbaren Artefakte, Monitor `failed`. Ein echter neuer Fehlschlag zählt als RED;
Exit 2 nur mit dem dokumentierten lokalen Importnachweis. Exit 0, 3, 4, 5 sowie
fehlende oder veraltete Berichte zählen nicht als RED. Exit 5 bleibt im Gate rot.

## P0.2 · Benötigte Ergebnisse vor automatischer Löschung schützen

**Entscheidung:** `--cleanup` aufschieben, wenn lokale Dateien noch gebraucht werden.
Kein zusätzlicher Exportpfad. Die Strategie steht bei `auto` erst nach der Triage fest.

- [x] In `tests/test_pipeline_resume.py` und `tests/test_pipeline_projection.py`
  die folgende Matrix für Erstabschluss und erneuten Aufruf derselben Task-ID prüfen.
  Nicht nur Statusfelder prüfen, sondern Dateien lesen und Hashes vergleichen.

| Fall mit `--cleanup` | Erwartung nach Prozessende |
|---|---|
| `test-only` oder `research-only` erfolgreich | Alle gemeldeten Artefakte und Metadaten existieren; SHA-256 stimmt. |
| Review `needs_human` | Worktree, Receipt und Checkpoint vorhanden; Monitor kann die Entscheidung für genau diesen Hash annehmen. |
| Triage `needs_human` | Hinweise zur Klärung bleiben erhalten; keine Review-Freigabe anbieten. |
| Abschluss unbestätigt, Apply-Fehler oder offenes Journal | Keine Löschung; Resume bzw. Recovery bleibt möglich. |
| Review bestanden, kein Apply angefordert | Bisherige Wirkung des ausdrücklich gesetzten `--cleanup` beibehalten; CLI warnt, dass späteres Apply entfällt. |
| Bestätigter, erfolgreich angewendeter Merge-Workflow | Worktree und Task-Metadaten entfernt; Zieländerung bleibt erhalten. |
| Ohne `--cleanup` | Bestehende Aufbewahrung unverändert. |

- [x] In `orchestrator/pipeline.py` Löschentscheidung und tatsächlichen Vollzug
  trennen. Aus dem bestätigten Zustand, Strategieterminal, `decide_outcome()` und
  Recovery-Status einmal entscheiden. `cleaned_up` erst nach erfolgreicher Entfernung
  setzen. Bei Teilfehlern tatsächliche Restpfade und nächsten Schritt melden.
- [x] `orchestrator/main.py` nennt bei aufgeschobener Bereinigung Grund und Speicherort.
  Den bestehenden Entscheidungsweg über `monitor/deps.py` mit `create_app(index=...)`
  prüfen, einschließlich Ablehnung eines nachträglich veränderten Standes.
- [x] Den separaten Alters-Cleanup in `orchestrator/cleanup.py` mit `tests/test_cleanup.py`
  gegen offene Entscheidungen und Journale prüfen. Aufbewahrungsfrist für abgeschlossene
  Outputs und bewusstes manuelles Löschen von der Sofortbereinigung unterscheiden.
  `README.md`, CLI-Hilfe und `docs/OPERATIONS.md` angleichen.

**Abnahme:** Kein erfolgreicher Lauf verweist unmittelbar nach automatischem Cleanup
auf fehlende Lieferdateien. Ein ausstehendes Review bleibt entscheidbar. Ein Fehler
beim Löschen erzeugt weder eine falsche Erfolgsmeldung noch einen zweiten Abschluss.

## P1.1 · Änderungsumfang im deterministischen Gate prüfen

- [x] `tests/test_gate.py`: Bei grünen Tests und korrektem Hash den Befund
  `docs` + ausschließlich `utils.py` reproduzieren. Zusätzlich README plus Code,
  Löschung von Code, Umbenennung von Code in Markdown, Symlink und `docs/tool.py`
  ablehnen. Reine zugelassene Dokumentänderungen als Positivkontrolle verwenden.
- [x] Vor Umsetzung eine kleine Pfadmatrix anhand der bestehenden Tickets festlegen:
  zum Start etwa `README.md` und Markdown unter `docs/`. Für reine README-Aufträge
  nur den konkreten README-Pfad zulassen, auch `docs/extra.md` ablehnen. Mischaufträge
  mit Produktivcode nicht stillschweigend als `docs` erweitern, sondern neu einordnen.
- [x] Strategiegrenze und Auftragsgrenze getrennt testen. `classification.scope`
  beschreibt Größe, keine Dateiliste. Eine eindeutige engere Pfadvorgabe aus dem
  eingefrorenen Auftrag vor dem Build festhalten. Für unklare Einschränkungen den
  vorhandenen Klärungspfad verwenden. Kein vom Builder gelieferter Plan darf den
  Umfang erweitern. Ohne verlässliche Pfadvorgabe keine exakte Ticketprüfung behaupten.
- [x] `orchestrator/stages_build.py` übergibt die wirksame Strategie und den
  gebundenen Umfang an den echten Verifier, nicht den Tickettext. In
  `orchestrator/changeset.py` eine gemeinsame Prüfung für alle `FileEntry`-Aktionen
  definieren, in `agents/verifier.py` vor `gate.passed` anwenden. Beide Seiten einer
  Umbenennung prüfen. Fehlende oder widersprüchliche Pflichtangaben nicht durch
  `implement` ersetzen. Bestehende Ablehnung mit Pfad und Grund verwenden.
- [x] Integration mit echtem Verifier für `auto`, Operator-Override, Reparatur und
  Resume. Alte Checkpoints ohne erforderliche Bindung nicht ungeprüft weiterverwenden.
  Echte und Fake-Parser abgleichen. `implement` und `refactor` behalten Test- und
  Lock-Regeln; Output-Strategien erhalten kein neues Gate. Katalogdoku nachziehen.

**Abnahme:** Außerhalb des Umfangs kein Gate-Pass, kein freigabefähiges Receipt und
kein Apply. Ein korrigierter Versuch kann regulär bestehen. Die Pfadprüfung bewertet
nicht die inhaltliche Richtigkeit der Dokumentation.

## P1.2 · Regressionstests auch gegen die Einreichung ausführen

- [x] In `tests/test_quality_checks.py` die Variante `query.strip().casefold()` mit
  einem Test für `search(["a b", "ab"], " ") == ["a b"]` aufnehmen. Sicherstellen,
  dass die Tests auf der Referenz bestehen und mindestens einen bisherigen Mutanten
  erkennen. Nur die Ausführung auf der Einreichung soll den neuen Befund erklären.
- [x] In `scripts/quality/checks.py::_implementation` dieselben erkannten Tests mit
  `_run` auf Referenz **und** eingereichter `solution.py` ausführen. Bestehende
  Verhaltens- und Mutationsprüfungen beibehalten. Fehlende Tests, fehlende Lösung,
  Testfehler und nicht prüfbare Läufe dürfen keine Freigabe ergeben. `Unchecked`
  getrennt von fachlichen Fehlern ausweisen. Nur vertrauenswürdige lokale Eingaben.
- [x] Beide Testpfade (unittest und pytest) und eine zweite Variante unabhängig
  vom Leerzeichenfall prüfen. Erst danach den Leerzeichenfall zusätzlich als feste
  Verhaltensprobe und Negativkontrolle in `scripts/quality/examples.py` aufnehmen.
- [x] `scripts/quality/catalog.py`, `tests/test_quality_report.py` und `docs/QUALITY.md`:
  Qualitätsversion erhöhen, alte Berichte getrennt halten, Kriterien, Kontrollzahlen
  und Prüfsummen neu ermitteln. Pipeline-Strategiekatalog bleibt v3.

**Abnahme:** Der fehlerhafte Kandidat scheitert, die Referenz besteht. Pilot- und
Vollkontrollen jeweils zweimal offline ausführen:
`mise exec -- python -m scripts.quality controls` und dieselbe Prüfung mit `--full`. Je Modus identische Berichte, alle erwarteten
Urteile, keine ungeprüften Kontrollen. Keine feste alte Kontrollzahl erzwingen.

## P1.3 und P1.4 · Qualität unter realistischen Bedingungen messen

- [ ] **P1.3:** Nach Abnahme der vier Fixes Eingaben, Qualitätsversion, Commit,
  Modellprofile, Budgets und Abbruchgrenzen nach `docs/QUALITY.md` einfrieren.
  Erst nach explizitem Operator-GO und Kostenfreigabe 20 Pilotläufe durchführen.
  Bei unvollständigen Paaren, unklaren Urteilen oder Budgetüberschreitung stoppen.
  180 Vollserienläufe nur nach eigener Freigabe. Kein Apply, kein Cleanup.
- [x] Pro Profil und Strategie Zähler und Nenner ausweisen: fachlich akzeptierte
  Aufgaben, fachlich falsche Freigaben unter den Freigaben, Erfolg ohne Reparatur,
  Gesamtkosten und Gesamtdauer je akzeptierter Aufgabe. Unprüfbare Fälle separat
  berichten; bei null akzeptierten Aufgaben keine Durchschnittswerte erfinden.
- [x] **P1.4:** Separat versionierte Mehrdatei-Fälle ergänzen, zunächst eine
  API-Änderung mit bestehendem Aufrufer, eine Migration mit Bestandsdaten und ein
  Folgeticket. Je Fall Referenz, absichtlich unvollständige Lösung, Prüfkriterien
  und unverändert zu erhaltende Dateien definieren. Erst nach Offline-Kalibrierung
  in eine künftige Serie aufnehmen; laufende Vergleiche nicht verändern.

## P2 · Kaltstart und Wiederherstellung

- [x] **P2.1:** Nach `docs/RETENTION.md` identische Vorher-/Nachher-Messungen
  mit isoliertem JetStream durchführen. In `monitor/index.py` Abruf, Dekodierung
  und Projektion getrennt messen. Teuersten Schritt zuerst optimieren. Mit
  `tests/test_monitor_index.py` gleiche Task-Zustände bei Replay und Live-Nachlauf
  nachweisen. Keine zweite Evidence-Quelle, keine pauschale Erhöhung der Limits.
- [x] Erst 2.000, 20.000 und 100.000 Events, dann 500.000 und 1 Mio. messen.
  Ziel: höchstens 5 s je angefangene 100.000 Events. Dashboard, Replay, Publish,
  Nachlauf, Speicher und Reichweite pro Profil mitberichten. Verfehlte Ziele
  ausdrücklich offen lassen und die belegbare Betriebsgrenze dokumentieren.
- [x] **P2.2:** In `tests/test_checkpoint_process.py`, `tests/test_apply.py` und
  `tests/test_cleanup.py` Prozessabbruch vor und nach Abschlussbestätigung, während
  Apply und vor Cleanup simulieren. Wiederanlauf mit fehlender Evidence und
  unterbrochener Verbindung prüfen. Kein doppeltes Apply, kein verlorenes offenes
  Receipt, keine Freigabe ohne Nachweis. Recovery-Schritte in `docs/OPERATIONS.md`
  mit temporärem Zielrepo nachvollziehen.

## Gemeinsame Freigabekriterien

- [x] Je Fix zuerst einen fehlschlagenden Regressionstest nachweisen, anschließend
  Positiv- und Negativfälle prüfen. Unit-Tests ohne NATS, Integration mit `nats_url`.
- [x] Je Paket `mise run lint && mise run typecheck && mise run test`; vor Abnahme
  der beiden Meilensteine zusätzlich `mise run coverage` (mindestens 85 %),
  Größen- und Modulgrenzen sowie `mise run test:all` prüfen. Ergebnisse festhalten.
- [x] Keine neuen Rollen, Strategien, Eventtypen, Startwege oder UI-Funktionen.
  Ohne ausdrückliches GO keine Host-UI, Wave 5, kostenpflichtigen Läufe oder
  Git-Schreiboperationen. Dieser Plan ersetzt keine dieser Freigaben.
