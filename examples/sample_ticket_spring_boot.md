# Ticket: Levenshtein-Distance

Erstelle in diesem Projekt einen Spring Boot 3 Microservice (Java 17, Maven), der die Levenshtein-Distance zwischen zwei Strings über HTTP ermittelt. Die Distance ist die minimale Anzahl an Einfüge-, Lösch- und Ersetzungsoperationen, um einen String in den anderen zu überführen.

Falls noch nicht vorhanden, lege `pom.xml` mit `spring-boot-starter-web` und `spring-boot-starter-test` sowie `src/main/java/com/example/levenshtein/LevenshteinApplication.java` mit `@SpringBootApplication` an.

Lege die Berechnung in `src/main/java/com/example/levenshtein/LevenshteinDistance.java` als `static int of(String a, String b)` ab. `DistanceController` (`src/main/java/com/example/levenshtein/DistanceController.java`) stellt `GET /distance?a=<string>&b=<string>` bereit und antwortet mit der Distance als Ganzzahl (`text/plain`). Fehlende Parameter beantwortet der Dienst mit HTTP 400.

Schreibe in `src/test/java/com/example/levenshtein/LevenshteinDistanceTest.java` Tests, die mindestens `of("kitten", "sitting") == 3`, `of("", "abc") == 3` und `of("abc", "abc") == 0` prüfen. Schreibe in `src/test/java/com/example/levenshtein/DistanceControllerTest.java` einen Test, der `GET /distance?a=kitten&b=sitting` mit Status 200 und Body `3` prüft.

Die Berechnung muss leere Strings, identische Strings und unterschiedlich lange Strings korrekt behandeln. Ändere keine Dateien außerhalb dieses Zielprojekts.
