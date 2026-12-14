# Dokumentation · NATSForge

Stand 13. Dezember 2026 · lokaler Einzelplatzbetrieb · Python 3.11 · Strategiekatalog v3 · Event-Schema v2

## Die Software-Fabrik kennenlernen

Wie wird aus einem Ticket eine geprüfte Änderung? Der [Einführungsfilm (MP4, 3:31 Min.)](video/NATSForge-Softwarefabrik.mp4) zeigt, wie die Agenten zusammenarbeiten, was Gate und Review prüfen und wie du im Monitor über die Übernahme entscheidest.

Für eine Vorstellung im Team gibt es die [Präsentation (PDF, 12 Folien)](video/NATSForge-Softwarefabrik.pdf). Die [Kapitelübersicht](video/README.md) ordnet jedem Filmkapitel die passenden Folien, den Sprechertext und weiterführende Anleitungen zu.

## Anleitungen

| Aufgabe | Einstieg |
|---|---|
| Einrichten und ohne Modell ausprobieren | [Schnellstart](../README.md#schnellstart--ohne-ki-in-wenigen-minuten) · [vollständiger Fake-Aufruf](../README.md#3-testlauf-ohne-ki) |
| Einen eigenen Auftrag vorbereiten | [Zielprojekt und Testvertrag](TARGET-CONTRACT.md) · [Beispielticket](../examples/sample_ticket.md) |
| Strategie und Modell wählen | [Katalog](../README.md#strategiekatalog-v3) · [Routing-Beispiel](../models.example.toml) · [Umgebung](../.env.example) |
| Lauf verfolgen und entscheiden | [Monitor und Events](MONITOR.md) · [Apply](../README.md#ergebnis-übernehmen) |
| Bestand migrieren, Kapazität einschätzen | [JetStream](OPERATIONS.md#jetstream) · [Messverfahren](OPERATIONS.md#reproduzierbarer-lasttest) |
| Abbruch beheben oder Platz schaffen | [Recovery](OPERATIONS.md#abgebrochenes-apply) · [Cleanup](OPERATIONS.md#alte-laufartefakte-aufräumen) |
| Grenzen der lokalen Installation verstehen | [Threat Model (EN)](THREAT-MODEL.md) |
| Projektstand bewerten | [Kritische Analyse: 79/100 für den lokalen Einzelplatzbetrieb](ANALYSE.md) · 14 Funktionsblöcke, Prüfergebnisse und offene Nachweise |
| Ergebnisse unabhängig prüfen | [Aufgabenkatalog, Auswertung und Abnahmebericht](QUALITY.md) |
| Reproduzierbare Benchmark-Tests planen | [Offline-Prüfstand](BENCHMARKS.md) · [Prüfplan: vom Offline-Katalog bis zu SWE-bench](superpowers/plans/2026-12-14-reproduzierbare-benchmark-tests.md) |
| Mit echten LLMs testen | [Live-Suite: Vorschau, Sicherheit, Kosten und Berichte](LIVE-TESTS.md) |
| Am Projekt arbeiten | [Entwicklungsregeln](../AGENTS.md) · [Tests](../README.md#tests) · [Designarchiv](superpowers/README.md) |

## Spickzettel

| Je zwei Seiten A4 | Im Browser | Druckfassung |
|---|---|---|
| Monitor bedienen, Dienste starten, Limits prüfen | [Monitor & mise](cheatsheet.html) | [PDF](cheatsheet.pdf) |
| Vom ersten Ticket bis zu Apply, Recovery und Folgeticket | [Projekt verwenden](cheatsheet-verwendung.html) | [PDF](cheatsheet-verwendung.pdf) |

**Für Review-Modus und RED die aktualisierten HTML-Fassungen verwenden.** Die PDFs enthalten noch die älteren Demo- und pytest-Hinweise.

Die HTML-Dateien sind die Quellen und funktionieren offline. Nach Änderungen in Chromium als PDF speichern: A4, Hochformat, 100 %, CSS-Seitenränder, Hintergrundgrafiken an, Browser-Kopf- und Fußzeilen aus. Beide Seiten auf vollständige Befehle und Seitenzahlen prüfen. Die PDFs sind Momentaufnahmen; bei abweichenden Werten die installierte Version, `mise tasks` und **System health · FACTORY** prüfen.

## Architektur auf einen Blick

[Standardablauf](diagram-pipeline.svg) · [Prozessgrenzen](diagram-isolation.svg) · [Event-Kette](diagram-events.svg)

CLI, UI-Subprozess und Queue-Worker verwenden denselben [RunSpec](../orchestrator/run_spec.py). Der [Eventvertrag](../events/schema.py) definiert Typen und Subjects. Der Monitor baut seine Ansicht daraus auf. Sidecars, Register und Worktree liefern Details, ersetzen aber kein fehlendes Event.
