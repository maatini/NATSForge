# Produktion der NATSForge-Videos

[Einführungsfilm, Folien und Kapitelübersicht](README.md) · [Sprechertext](fabrik/sprecher.md)

Die folgenden Produktionsnotizen enthalten auch die früheren Fallstudien. Die Dateinamen der lokalen Exporte beziehen sich auf `docs/video/dist/`.

## Einführung erneut exportieren

Im Projektstamm starten. Der Export verwendet das lokale Sprachmodell Thorsten aus der Kurzfilmproduktion, Node.js 24, librsvg, FFmpeg und für die PDF-Datei zusätzlich pdfunite. Die Monitorbilder liegen unter `fabrik/monitor/`. Die Produktion startet keinen Auftrag. Alle Ausgaben in `dist/` sind lokal und werden von Git ignoriert.

```sh
mise exec -- uv run --offline --no-project --with piper-tts==1.3.0 python docs/video/fabrik/ton.py
node docs/video/fabrik/render.mjs --preview
node docs/video/fabrik/render.mjs
node docs/video/fabrik/folien.mjs
```

Der Videoexport prüft Kapitel, Bildzahl, Tonspur und Untertitel und dekodiert den Film vollständig. Wer nur das Bild ändert, kann die vorhandene Tonspur mit ihren Zeitmarken weiterverwenden und den ersten Schritt auslassen.

Nach der Prüfung die drei Dateien für die Dokumentation im Projektstamm aktualisieren. So bleiben die Links in den Anleitungen bei einem neuen Export unverändert.

```sh
cp docs/video/dist/NATSForge-Softwarefabrik.mp4 docs/video/dist/NATSForge-Softwarefabrik.pdf docs/video/dist/NATSForge-Softwarefabrik.de.srt docs/video/
```

## Fallstudie · Vom Ticket zur geprüften Änderung

Film ansehen · 7 Minuten · Full HD (`NATSForge-Kompakt.mp4`) · Deutsche Untertitel (`NATSForge-Langfassung.de.srt`) · Schnittprojekt (`Schnittprojekt.zip`)

Wie lässt sich nachweisen, dass eine neue Schaltfläche die Arbeitszeit wirklich verkürzt? Im Film verfolgen wir das [Ticket für das Profil „Kompakt“](langfassung/kompakt.md) durch NATSForge. Wir prüfen die Tests, vergleichen die Änderungen im Monitor und probieren das Ergebnis im Browser aus.

| Beginn | Kapitel |
|---|---|
| 00:00 | Ein Test, der zu wenig verrät |
| 00:40 | Das Ziel vorbereiten |
| 01:27 | Den Auftrag formulieren |
| 02:19 | Den Lauf starten und verfolgen |
| 03:09 | Was ein guter Test nachweist |
| 03:57 | Fehler lesen und einordnen |
| 04:45 | Die Änderung beurteilen |
| 05:29 | Die Übernahme kontrollieren |
| 06:15 | Die Wirkung im Browser prüfen |

Der Film kombiniert ausgewählte Bildschirmbilder eines echten Monitorlaufs mit Erklärgrafiken. Der Profilwechsel ab 06:24 ist eine durchgehende Browseraufnahme. Für die Aufnahme lud der Browser HTMX 2.0.8 aus dem lokalen Monitor anstelle der externen Version 2.0.4. Die App-Dateien blieben dabei unverändert.

Gate und Review bestanden im ersten Durchlauf. Den fehlgeschlagenen Test haben wir auf einer zweiten Kopie des Ausgangsstands mit den neuen Tests reproduziert. Der gezeigte Reparaturfall ist ein gekennzeichnetes Beispiel. Apply schrieb vier Dateien ausschließlich in die Aufnahmekopie. Dort bestanden anschließend 107 Tests, vorher waren es 81.

Ausgangsstand (`pomodoro-film.zip`) · Geprüfte App mit Kompakt (`pomodoro-kompakt.zip`)

Die beiden Archive entpacken sich in getrennte Ordner. Das Schnittprojekt enthält die 110 fertigen Bildtafeln, die Browsersequenz, die Tonspur, die Untertitel und ein Skript für den erneuten Export. Die Anleitung liegt im Archiv. Alle Dateien in `dist/` sind lokale Ausgaben und werden von Git ignoriert.

## Kurzfilm · Die vierte Pause

Film (`NATSForge.mp4`) · Stimme ohne Musik (`Hoerprobe.m4a`) · Untertitel (`NATSForge.de.srt`) · Storyboard (`Storyboard.jpg`) · Titelbild (`Titel.png`)

Die 60 Sekunden lange Fallstudie zeigt, wie NATSForge eine Änderung prüft. Nach der vierten Arbeitsphase liefert ein Pomodoro-Timer nur fünf Minuten Pause. Im Ticket sind 15 Minuten vereinbart. Der Film verfolgt diesen Fehler vom Test bis zur Übernahme der Korrektur.

### Ablauf des Kurzfilms

| Beginn | Szene | Kernaussage |
|---|---|---|
| 00:00 | Die vierte Pause | Die Uhr zählt richtig, die Pausenlänge stimmt trotzdem nicht. |
| 00:05 | Ticket | Die vierte Pause soll länger dauern als die ersten drei. |
| 00:12 | Test | Der Tester legt den Sollwert von 900 Sekunden vor der Umsetzung fest. Der Builder darf die Testdatei nicht ändern. |
| 00:28 | Fehlerkorrektur | Das Gate meldet eine Abweichung. Der Builder ergänzt die fehlende Bedingung. Das Gate führt denselben Test erneut aus. |
| 00:43 | Freigabe | Das Review gilt für den geprüften Stand. Eine nachträgliche Änderung am Paket stoppt die Übernahme. |
| 00:52 | Monitor | Dry run zeigt die Vorschau. Die Bestätigung von Apply übernimmt den geprüften Stand ohne Commit. |

Der Fehler und die Monitoransichten sind illustrative Beispiele. Es wurde kein Auftrag gestartet. Die Codezeilen stammen aus dem [Test für die vierte Runde](../../examples/pomodoro/tests/test_timer.py) und der [Phasenlogik](../../examples/pomodoro/pomodoro/timer.py). Das [Beispielticket](../../examples/pomodoro-timer.md) beschreibt den gesamten Funktionsumfang.

### Produktion des Kurzfilms

Die synthetische deutsche Männerstimme stammt aus [Piper, de_DE-thorsten-high](https://huggingface.co/rhasspy/piper-voices/tree/main/de/de_DE/thorsten/high). Beim ersten Aufruf lädt der Generator Modell, Konfiguration und Modellkarte in `build/thorsten/`. Die Sprachsynthese erfolgt lokal. Die Hörprobe enthält die ersten vier Abschnitte ohne Musik.

Im Projektstamm beginnen. Die Produktion setzt mise, uv, Node.js 24, librsvg mit `rsvg-convert`, FFmpeg mit libx264 und ffprobe sowie Helvetica Neue und Menlo voraus.

```sh
mise exec -- uv run --no-project --with piper-tts==1.3.0 python docs/video/voice.py
cd docs/video
node sound.mjs
node render.mjs --preview
node render.mjs
sh finish.sh
```

[sprecher.json](sprecher.json) enthält je Eintrag den Szenennamen, Untertitel, die anschließende Pause in Sekunden und optional einen abweichenden Aussprachetext. [timeline.mjs](timeline.mjs) richtet die Szenen an den erzeugten Audiodateien aus. Bei neuem Sprechertext alle Schritte wiederholen. Für Änderungen an den Grafiken in [scenes.mjs](scenes.mjs) reichen die letzten drei Befehle.

[check.mjs](check.mjs) prüft beim letzten Schritt die fertige Datei einschließlich der eingebetteten Untertitel. Die Ausgaben in `dist/` und die Zwischenstände in `build/` bleiben lokal und sind von Git ignoriert.

## Drehbuch und Vorproduktion der Langfassung

Interaktives Drehbuch mit Ton (`Drehbuch.html`) · Druckfassung (`Drehbuch.pdf`) · Probeschnitt (`Formularprobe.mp4`) · Sprecher (`NATSForge-Langfassung.m4a`) · Untertitel (`NATSForge-Langfassung.de.srt`) · Drehpaket (`Drehpaket.zip`)

In der HTML-Datei startet die Wiedergabe über den Audioplayer oder über die Zeitmarken der 36 Einstellungen. Das PDF enthält die Drehhinweise, das Ticket und die Referenzbilder. Der frühere Probeschnitt umfasst Kapitel 3 und die erste Einstellung von Kapitel 4. Er entstand vor dem Monitorlauf mit Beispielwerten im offline ausgefüllten Originalformular.

Die [Regievorlage](langfassung/regie.md) und das [Ticket](langfassung/kompakt.md) sind die editierbaren Quellen. Das Drehpaket enthält außerdem die unveränderte Beispielanwendung aus Git als separates Archiv. Das Paket im Projektstamm entpacken, damit die Pfade auf Seite 11 der Druckfassung stimmen.

### Tonspur, Drehbuch und Probeschnitt neu erzeugen

Die folgenden Schritte verwenden das bereits für den Kurzfilm geladene Sprachmodell, die Projektwerkzeuge und lokal installiertes Chrome. Die temporären uv-Umgebungen ändern die Fabrikabhängigkeiten nicht. Das Layout rendert Originalvorlagen in einem Browser ohne Netzwerkzugriff. Alle Befehle beginnen im Projektstamm.

```sh
mise exec -- uv run --no-project --with piper-tts==1.3.0 python docs/video/langfassung/narrate.py
mise exec -- uv run --no-project --with playwright==1.59.0 --with jinja2==3.1.6 python docs/video/langfassung/layout.py
(cd docs/video/langfassung && node check.mjs)
git archive --format=zip --prefix=pomodoro-film/ --output=docs/video/dist/pomodoro-film.zip HEAD:examples/pomodoro
zip -q docs/video/dist/Drehpaket.zip docs/video/dist/Drehbuch.{html,pdf} docs/video/dist/Formularprobe.mp4 docs/video/dist/NATSForge-Langfassung.{m4a,de.srt} docs/video/dist/pomodoro-film.zip docs/video/langfassung/{regie,kompakt}.md
```

Für einen erneuten Export des fertigen Films genügt das Schnittprojekt (`Schnittprojekt.zip`). Der Export funktioniert ohne laufenden Monitor und ohne weiteren Agentenauftrag.
