# NATSForge – Die Software-Fabrik

[Video (MP4, 3:31 Min., Full HD)](NATSForge-Softwarefabrik.mp4) · [Präsentation (PDF, 12 Folien)](NATSForge-Softwarefabrik.pdf) · [Sprechertext](fabrik/sprecher.md) · [Deutsche Untertitel (SRT)](NATSForge-Softwarefabrik.de.srt)

Du gibst der Fabrik ein Ticket und legst fest, was du brauchst. Für eine erste Einschätzung genügt ein Plan. Willst du einen Fehler nachvollziehen, kannst du Tests anfordern. Für eine vollständige Umsetzung zeigt der Film, wie die Agenten die Änderung vorbereiten und wie du das geprüfte Ergebnis im Monitor beurteilst.

## Filmkapitel und Folien

Die Kapitel führen zum jeweiligen Abschnitt im Sprechertext. Die Zeitangaben beziehen sich auf das Video, die Foliennummern auf die Seiten im PDF.

| Ab | Folien | Kapitel | Zum Vertiefen |
|---|---|---|---|
| 00:00 | 1–2 | [Was die Fabrik liefert](fabrik/sprecher.md#was-die-fabrik-liefert) | [Strategie wählen](../../README.md#strategiekatalog-v3) |
| 00:32 | 3–4 | [Einen Auftrag starten](fabrik/sprecher.md#einen-auftrag-starten) | [Zielprojekt vorbereiten](../TARGET-CONTRACT.md) |
| 01:06 | 5–6 | [Wie die Agenten zusammenarbeiten](fabrik/sprecher.md#wie-die-agenten-zusammenarbeiten) | [Pipeline im Überblick](../diagram-pipeline.svg) |
| 01:52 | 7 | [Zwei Prüfungen für dieselbe Änderung](fabrik/sprecher.md#zwei-prüfungen-für-dieselbe-änderung) | [Gate und Review](../../README.md#101--so-funktioniert-es) |
| 02:24 | 8–9 | [Was der Monitor zeigt](fabrik/sprecher.md#was-der-monitor-zeigt) | [Ansichten und Events](../MONITOR.md#die-richtige-ansicht-finden) |
| 02:51 | 10–12 | [Die Entscheidung bleibt bei dir](fabrik/sprecher.md#die-entscheidung-bleibt-bei-dir) | [Ergebnis übernehmen](../../README.md#ergebnis-übernehmen) |

Für eine kurze Vorstellung im Team reichen drei Folien. **Folie 2** zeigt die möglichen Ergebnisse, **Folie 5** die Aufgaben der sechs Agenten und **Folie 11** den Weg von der Vorschau bis zur Übernahme.

Die Monitorbilder zeigen einen aufgezeichneten Lauf. Die Laufzeit und die 107 bestandenen Tests gelten für dieses Beispiel. Die Reparatur und die nachträgliche Änderung am geprüften Paket sind zur Erklärung dargestellt.

## Selbst ausprobieren

Mit dem [Schnellstart ohne KI](../../README.md#schnellstart--ohne-ki-in-wenigen-minuten) kannst du den Ablauf ohne API-Key ausprobieren.

Für den auf Folie 12 vorgeschlagenen Lauf brauchst du ein [eingerichtetes Modell](../../README.md#4-lauf-mit-echtem-modell). Öffne im [Monitor](../MONITOR.md#start-und-auftrag) **New run → Advanced options** und wähle unter **Strategy override** den Eintrag `research-only`. Der Lauf endet nach Recherche und Planung.

[Alle Anleitungen](../README.md) · [Produktionsnotizen und Export](PRODUKTION.md)
