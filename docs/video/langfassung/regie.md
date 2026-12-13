# NATSForge · Vom Ticket zur geprüften Änderung

## Ein Test, der zu wenig verrät

### Die vierte Pause
Bild | Timer in Klassik. 25:00 zeigen. Im Leerlauf siebenmal „Überspringen“ bis zur langen Pause. Die mittleren Klicks schneiden.
S | Nach der vierten Arbeitsphase zeigt der Timer fünfzehn Minuten Pause.
S | Das ist genau der Wert, den wir erwarten. Aber reicht das als Test?

### Der Auftrag
Bild | Vorheraufnahme mit den drei vorhandenen Profilen. Daneben einblenden „Kompakt · 20 / 5 / 15“. Die neue Schaltfläche noch nicht zeigen.
S | Wir erweitern den Pomodoro-Timer um ein Profil für kürzere Arbeitsphasen.
S | Es heißt Kompakt. Die Arbeit dauert zwanzig Minuten, die kurze Pause fünf.

### Der blinde Fleck
Bild | Vergleichsgrafik. Klassik 25 / 5 / 15 über Kompakt 20 / 5 / 15. Erst beide 15er, dann 25 und 20 farblich hervorheben.
S | Die lange Pause dauert in beiden Profilen gleich lang.
S | Selbst wenn die Auswahl völlig wirkungslos wäre, würde dieser eine Test bestehen.

### Die Leitfrage
Bild | Vom direkten Vergleich auf den Filmtitel überblenden. Die Zeile mit 20 Minuten im Ticket markieren. Titel zwei Sekunden stehen lassen.
S | Entscheidend ist also, ob der Wechsel tatsächlich die Arbeitszeit verkürzt.
S | Wir verfolgen diese Anforderung in NATSForge vom Ticket bis zur Übernahme.

## Das Ziel vorbereiten

### Ausgangspunkt
Bild | Im Editor die getrennte Aufnahmekopie examples/pomodoro-film zeigen. Nur pomodoro/, tests/ und factory.toml aufklappen. Original geschlossen lassen.
S | Für die Aufnahme verwenden wir eine Kopie des vorhandenen Beispielprojekts.
S | Damit lassen sich die Änderungen später direkt mit dem Ausgangszustand vergleichen.

### Testvertrag
Bild | factory.toml öffnen. Im Block [gate] die Liste command und im Block [tester] die Zeile write_roots markieren. Langsam nacheinander.
S | Im Zielprojekt steht, wie die Tests ausgeführt werden.
S | Hier ist es das Python-Testwerkzeug pytest. Neue Tests gehören in den Testordner.

### Ausgangslage prüfen
Bild | Terminal im Zielordner. python3 -m pytest -q ausführen. Bis zur tatsächlichen Zusammenfassung schneiden und die letzte Zeile kurz halten.
S | Wir führen diesen Befehl vor dem Auftrag aus.
S | Wenn bereits ein Test scheitert, klären wir zuerst die Ursache.
S | Sonst lässt sich ein späterer Fehler nur schwer der neuen Funktion zuordnen.

### Dienste starten
Bild | Zurück im Fabrikstamm. mise run nats, dann mise run ui. Im Browser 127.0.0.1:8765 öffnen. Auf „NATS connected“ zoomen.
S | Die Umgebung und der Modellzugang sind hier bereits eingerichtet.
S | Wir starten den Nachrichtendienst und öffnen den lokalen Monitor.
S | Die Verbindungsanzeige oben bestätigt, dass der Monitor die Ereignisse empfangen kann.

## Den Auftrag formulieren

### Profil auswählen
Bild | New run öffnen, bei Bedarf Configure run aufklappen. Unter Load from file die Datei kompakt.md wählen. In Ticket markdown auf den ersten Punkt zoomen.
S | Das Ticket beschreibt das Verhalten aus Sicht der Person, die den Timer bedient.
S | Nach der Auswahl muss die Anzeige zwanzig Minuten zeigen.
S | Außerdem muss erkennbar sein, welches Profil gerade aktiv ist.

### Grenzen festhalten
Bild | Im selben Text die Zeile zum Wechsel während der laufenden oder pausierten Phase markieren. Keine weitere Seite öffnen.
S | Was passiert bei einem Profilwechsel während der Arbeit?
S | Wer mitten in einer Sitzung ein anderes Profil anklickt, soll seine Restzeit behalten.
S | Diese Regel gilt auch, wenn die Sitzung gerade pausiert.

### Den Auftrag eingrenzen
Bild | Den letzten Absatz mit Testvorgaben zeigen. Zwei Zeilen einblenden „Neue Tests“ und „Bestehende Profile unverändert“. Dann Auswahl aufheben.
S | Die bisherigen Profile behalten ihre Zeiten. Die bisherigen Tests bleiben bestehen.
S | Für die neue Funktion kommen eigene Tests hinzu.
S | So bleibt beim Vergleich sichtbar, welche Erwartungen schon vorher galten.

### Ziel kontrollieren
Bild | Repository auf pomodoro-film stellen. Create new target deaktiviert lassen. Den Pfad und den Hinweis „likely test command“ zusammen zeigen.
S | Jetzt wählen wir die Projektkopie aus, die den Timer bereits enthält.
S | Der kurze Hinweis unter der Auswahl hilft bei der Orientierung.
S | Den genauen Testbefehl haben wir in der Projektdatei geprüft.

## Den Lauf starten und verfolgen

### Eine Umsetzung anfordern
Bild | Review mode → strict (live review). Advanced options → Strategy override → implement. Research → Never. Übrige Felder unverändert lassen.
S | Wir wollen eine Änderung mit Tests und einer eigenen Prüfung des Codes.
S | Deshalb wählen wir für diesen Lauf die Umsetzung und eine echte Begutachtung.
S | Die Aufgabe lässt sich vollständig aus dem vorhandenen Projekt lösen.

### Auftrag starten
Bild | Pfad ein letztes Mal zeigen. Start run einmal anklicken. Den Wechsel zur Aufgabe aufnehmen und die kurze Kennung im Kopf markieren.
S | Mit dem Start erhält der Auftrag eine eindeutige Kennung.
S | Damit finden wir den Lauf später auch unter ähnlichen Aufträgen wieder.

### Fortschritt einordnen
Bild | Overview → Stage timeline. Beim Sprung vom Start zur abgeschlossenen Planung „Wartezeit gekürzt“ einblenden. Nur vorhandene Stufen zeigen.
S | Die Übersicht zeigt, welche Arbeitsschritte bereits abgeschlossen sind.
S | Daraus lässt sich keine verlässliche Restzeit berechnen.
S | Das Schreiben und Prüfen des Codes kann deutlich länger dauern als die Planung.

### Den Plan lesen
Bild | Sources → Plan öffnen. Textstelle zu Profilwerten und Auswahl zeigen. Bei anderer Formulierung den tatsächlichen Wortlaut verwenden. Ticket zum Abgleich aufklappen.
S | Im Plan suchen wir nach zwei Stellen, die zusammenpassen müssen.
S | Die Zeitsteuerung braucht neue Werte. Die Oberfläche muss die Auswahl weitergeben.
S | Eine zusätzliche Schaltfläche allein würde unseren Auftrag nur zur Hälfte erfüllen.

## Was ein guter Test nachweist

### Der erste Nachweis
Bild | Activity → Show → file changes. Neue Testdatei lokalisieren. In Changes die echte Datei öffnen und die Auswahl von compact zeigen.
S | Der Tester schreibt die Prüfungen, bevor der nächste Agent die Funktion umsetzt.
S | Sehen wir uns an, woran die Tests einen erfolgreichen Wechsel erkennen.

### Ein aussagekräftiger Vergleich
Bild | Grafik über dem Testausschnitt. Klassik 1 500 s → Kompakt 1 200 s. Im echten Test die entsprechende Zeitangabe oder Anzeige markieren.
S | Im Standardprofil beginnt eine Arbeitsphase mit eintausendfünfhundert Sekunden.
S | Nach dem Wechsel müssen es eintausendzweihundert sein.
S | Damit würde ein wirkungsloser Klick sofort auffallen.

### Die vierte Runde
Bild | Vier Fokusrunden als schmale Zeitleiste mit 5 / 5 / 5 / 15 Minuten Pause. Im Test die kontrollierten Zeitwerte zeigen. Keine reale Wartezeit suggerieren.
S | Für die lange Pause prüfen wir zusätzlich die Reihenfolge der Phasen.
S | Der Timer erhält die aktuelle Zeit als Eingabe.
S | Der Test kann deshalb bis zum Ende einer Runde springen, ohne zwanzig Minuten zu warten.

### Die Aufgaben trennen
Bild | Geteilte Grafik. Links Tester → tests/, rechts Builder → pomodoro/. Links den unveränderten Test stehen lassen, rechts die Umsetzung einblenden.
S | Der nächste Agent setzt die Funktion in einer eigenen Arbeitskopie um.
S | Die Tests seines Vorgängers darf er dabei nicht ändern.
S | Eine falsche Dauer muss er also im Programm korrigieren.

## Fehler lesen und einordnen

### Der erste Fehlschlag
Bild | Test results → Tester · attempt 1. Tatsächlich verfügbare Ausgabe öffnen. Den betroffenen Testnamen und die konkrete Ursache markieren.
S | Ein fehlgeschlagener Test kann an dieser Stelle genau das gewünschte Ergebnis sein.
S | Vor der Umsetzung fehlt das neue Profil noch.
S | Wichtig ist, dass der Test tatsächlich an dieser fehlenden Funktion scheitert.

### Ein Gegenbeispiel
Bild | Separate Tafel „Beispiel · fehlende Abhängigkeit“. Eine Meldung wie „ModuleNotFoundError“ als Beispiel setzen. Danach zum echten Lauf zurückkehren.
S | Fehlt dagegen eine benötigte Bibliothek, kann schon das Laden der Tests scheitern.
S | Der Fehler sagt dann nichts darüber aus, ob der Profilwechsel funktioniert.

### Der unabhängige Testlauf
Bild | Test results → Gate. Befehl mit factory.toml vergleichen, soweit sichtbar. Ergebnis und Versuch zeigen. Bei fehlender Ausgabe nur den belegten Status verwenden.
S | Nach der Umsetzung führt die automatische Prüfung den vereinbarten Testbefehl aus.
S | Hier zählt das tatsächliche Ergebnis. Auch eine leere Testsammlung reicht nicht aus.

### Eine mögliche Korrektur
Bild | Als „Beispiel · möglicher Reparaturversuch“ kennzeichnen. 1 500 statt 1 200 s → Builder → erneute Prüfung. Keine erfundene Meldung im Monitor.
S | Angenommen, nach dem Wechsel erscheinen weiterhin fünfundzwanzig Minuten.
S | Dann kann der zuständige Agent die Umsetzung nachbessern.
S | Beim nächsten Versuch muss derselbe Test die kürzere Dauer bestätigen.

## Die Änderung beurteilen

### Ergebnisse unterscheiden
Bild | Activity → Show → gate / review. Erst die automatische Prüfung, dann das tatsächliche Urteil markieren. Bei offenen Entscheidungen auf die Aufnahmehinweise wechseln.
S | Die Tests beantworten konkrete Fragen zur Funktion.
S | Ein weiterer Agent bewertet anschließend die Qualität des Codes.
S | Beide Ergebnisse lassen sich im Monitor getrennt nachvollziehen.

### Im Vergleich lesen
Bild | Changes → View → Split. Über Find file… zuerst timer.py suchen. Den vorhandenen und den neuen Eintrag einander gegenüberstellen.
S | Im direkten Vergleich sehen wir, ob sich auch die bisherigen Zeiten geändert haben.
S | Für unseren Auftrag soll nur ein neues Profil hinzukommen.

### Die Verbindung prüfen
Bild | Dateifilter leeren. Im geänderten HTML die Schaltfläche „Kompakt“ markieren. Profilkennung mit der Zeitsteuerung vergleichen. Danach alle Filter zurücksetzen.
S | Anschließend vergleichen wir die Kennung der Schaltfläche mit der in der Zeitsteuerung.
S | Schon ein Tippfehler könnte dazu führen, dass die Auswahl ins Leere läuft.

### Der geprüfte Stand
Bild | Grafik „Prüfung A → Review A → Übernahme A“. Letztes A durch B ersetzen, Übernahme sperren. Als Erklärung kennzeichnen, keine Datei verändern.
S | Die Freigabe gehört zu genau dem Stand, den beide Prüfungen gesehen haben.
S | Ändert sich danach eine Datei im Paket, passt ihre Prüfsumme nicht mehr.
S | Die Übernahme bricht in diesem Fall ab.

## Die Übernahme kontrollieren

### Freigabe und Ziel
Bild | Zurück im echten Lauf. Checks passed, Checkliste und Target im Bereich Changes & apply zeigen. Am Ende des Zielpfads pomodoro-film hervorheben.
S | Die Prüfungen sind abgeschlossen. Im Zielprojekt steht weiterhin die bisherige Version.
S | Bevor wir dort etwas ändern, vergleichen wir den Zielpfad mit unserer Aufnahmekopie.

### Vorschau
Bild | Dry run anklicken. „Dry run ok“ und die tatsächliche Dateiliste zeigen. Auf zusätzliche Dateien oder Löschungen achten.
S | Die Vorschau zeigt, welche Dateien die Übernahme betreffen würde.
S | Wir erwarten Änderungen an der Zeitsteuerung, der Oberfläche und den neuen Tests.
S | Eine unerwartete Löschung wäre ein Grund, hier anzuhalten.

### Bewusste Entscheidung
Bild | Nur am freigegebenen Aufnahmeziel Apply anklicken. Dialog „Apply the sealed changes? This writes files.“ lesbar halten. Erst dann bestätigen.
S | Stimmen Ziel und Umfang, bestätigen wir die Übernahme.
S | Jetzt werden die geprüften Änderungen in die Projektkopie geschrieben.

### Im Ziel nachprüfen
Bild | Reale Abschlussmeldung zeigen. Im Zielordner python3 -m pytest -q ausführen. Abschließende Zusammenfassung lesbar halten. Ergebnis nicht vorwegnehmen.
S | Die Änderungen sind noch nicht als eigener Stand in Git gespeichert.
S | Wir führen die Tests noch einmal direkt im Zielordner aus.
S | Damit prüfen wir den Stand, mit dem wir anschließend weiterarbeiten.

## Die Wirkung im Browser prüfen

### Der erste Start
Bild | In der Aufnahmekopie python3 -m pomodoro ausführen. Browser neu laden. Klassik mit 25:00 und die neue Schaltfläche „Kompakt“ im selben Bild halten.
S | Nach dem Neustart ist wie bisher das Standardprofil aktiv.
S | Daneben steht die neue Auswahl. Wir wiederholen den wichtigsten Test im Browser.

### Den Wechsel belegen
Bild | Kompakt anklicken. Hervorhebung und 20:00 zeigen. Zurück zu Klassik, dann erneut Kompakt wählen. Beide Wechsel ohne Schnitt aufnehmen.
S | Beim Wechsel zu Kompakt springt die Anzeige von fünfundzwanzig auf zwanzig Minuten.
S | Wechseln wir zurück, erscheint wieder die ursprüngliche Dauer.

### Die Grenze ausprobieren
Bild | Mit Kompakt starten. Nach einigen Sekunden Pause wählen. Restzeit stehen lassen, auf Klassik klicken und die unveränderte Auswahl zeigen.
S | Wir halten die laufende Sitzung an und versuchen, das Profil zu wechseln.
S | Die Restzeit bleibt erhalten. Auch die Markierung bleibt bei Kompakt.

### Rückkehr zur Frage
Bild | Zurücksetzen, mit Überspringen durch die Phasen gehen. Lange Pause und Runde 4 zeigen. Schlussbild mit 25:00 → 20:00 und 15:00. Zwei Sekunden halten.
S | Nach der vierten Runde stehen wieder fünfzehn Minuten auf der Uhr.
S | Erst der Vergleich mit der Arbeitszeit zeigt, dass wirklich das neue Profil aktiv ist.
S | Genau dieser Unterschied gehört ins Ticket und in den Test.
