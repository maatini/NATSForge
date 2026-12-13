# NATSForge · Die Software-Fabrik

## Was die Fabrik liefert

NATSForge ist eine lokale Software-Fabrik für die Entwicklung mit KI.
Du beschreibst das Ziel. Die Fabrik koordiniert die Arbeit mehrerer Agenten.
Im Monitor siehst du, wer was geändert hat und wie das Ergebnis geprüft wurde.

Was soll am Ende herauskommen?
Wenn du erst den Aufwand einschätzen willst, lässt du einen Lösungsweg recherchieren und planen.
Willst du einen Fehler belegen, kannst du einen Test anfordern, der ihn reproduziert.
Oder du lässt die Änderung umsetzen und bekommst nach der Prüfung ein Paket zur Übernahme.

## Einen Auftrag starten

Schauen wir uns an, wie die Fabrik eine neue Funktion entwickelt.
Im Monitor öffnest du einen neuen Lauf und wählst das Projekt aus.
Im Ticket beschreibst du, was sich ändern soll und was so bleiben muss, wie es ist.
Woran würdest du erkennen, dass die Aufgabe gelöst ist? Genau das gehört ins Ticket.

Mit dem Start übernimmt der Orchestrator die Koordination.
Er prüft zuerst, ob der vereinbarte Testbefehl im Projekt verfügbar ist.
Für die Änderungen legt er eine eigene Arbeitskopie an.
So kannst du das Ergebnis später mit deinem Projekt vergleichen.

## Wie die Agenten zusammenarbeiten

Die erste Einschätzung übernimmt die Triage.
Sie ordnet die Aufgabe ein. Daraus leitet die Fabrik den Ablauf und den erlaubten Aufwand ab.
Wenn Fachwissen fehlt, kann ein eigener Agent vorab Quellen im Netz recherchieren.

Der Planer zerlegt den Auftrag in Schritte und hält fest, welche Teile des Projekts betroffen sind.
Die Agenten arbeiten in getrennten Prozessen. Sie haben keinen gemeinsamen Chat.
Der Plan ist deshalb ein wichtiges Bindeglied. Die nächsten Agenten können ihn direkt lesen.

Zuerst schreibt der Tester einen Test für das gewünschte Verhalten.
Dieser Test muss am bisherigen Stand scheitern. Sonst wäre unklar, ob er die Lücke erkennt.
Erst jetzt schreibt ein anderer Agent, der Builder, den passenden Code.
Die Tests sind zu diesem Zeitpunkt festgeschrieben.

## Zwei Prüfungen für dieselbe Änderung

Wie lässt sich nun feststellen, ob die Umsetzung gelungen ist?
Die erste Prüfung läuft nach festen Regeln. Das sogenannte Gate führt die Tests aus.
Es kontrolliert auch, ob der Builder die festgeschriebenen Tests verändert hat.
Scheitert die Prüfung, kann der Builder nachbessern. Dann prüft das Gate erneut.

Sind die Tests bestanden, bleibt eine zweite Frage. Wie gut ist die Lösung?
Dafür liest der Reviewer den Code und die protokollierten Arbeitsschritte.
Er kann zum Beispiel auf unnötige Änderungen hinweisen oder eine Entscheidung von dir verlangen.

## Was der Monitor zeigt

Woher weiß der Monitor, was in den einzelnen Prozessen passiert ist?
Die Fabrik zeichnet Ereignisse in NATS JetStream auf.
Dazu gehören Dateiänderungen, Testergebnisse und das Urteil des Reviewers.

Hier sehen wir einen echten Lauf. Die Übersicht zeigt, wann welcher Agent aktiv war.
In gut zwei Minuten hat die Fabrik vier Dateien bearbeitet.
Alle 107 Tests haben bestanden. Auch der Reviewer hat die Änderung freigegeben.

## Die Entscheidung bleibt bei dir

Eine Prüfsumme verbindet beide Urteile mit genau diesem Stand der Dateien.
Ändert sich das Paket danach, stoppt die Übernahme.

Im Monitor vergleichst du die Änderungen mit deinem Auftrag.
Die Vorschau zeigt dir, welche Dateien die Fabrik ins Zielprojekt schreiben würde.
Erst wenn du die Übernahme bestätigst, kopiert sie die geprüften Dateien.
Wann du die Änderungen in Git festhältst, entscheidest du selbst.

NATSForge ist ein Prototyp für den eigenen Rechner. Die Agenten laufen dort als lokale Prozesse.
Für den Einstieg genügt ein Auftrag für einen Plan.
So siehst du, wie die Fabrik deine Aufgabe versteht, bevor du sie umsetzen lässt.
