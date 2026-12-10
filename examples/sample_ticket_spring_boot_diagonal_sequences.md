# Ticket: Levenshtein — Diagonalvariante und generische Sequenzen

Erweitere den bestehenden Spring-Boot-3-Microservice (Java 17, Maven) um zwei Fähigkeiten: eine Variante der Levenshtein-Berechnung, die das DP-Gitter entlang der Anti-Diagonalen füllt, und die Berechnung für beliebige Sequenzen von Objekten. Die bestehende String-API `LevenshteinDistance.of(String, String)` und der Endpunkt `GET /distance` bleiben in Verhalten und Signatur unverändert.

## Generische Sequenzen

Lege `src/main/java/com/example/levenshtein/SequenceDistance.java` an. Die Klasse stellt bereit:

```java
public static <T> int of(List<T> a, List<T> b)
```

- Elemente werden mit `Objects.equals` verglichen. Damit funktionieren `null`-Elemente und beliebige Wertobjekte, etwa Records mit `equals`.
- Eine `null`-Liste wird wie eine leere Liste behandelt.
- Klassische zweizeilige Dynamic-Programming-Berechnung: `O(n*m)` Zeit, `O(min(n,m))` Speicher, Einfügen, Löschen und Ersetzen kosten je 1.
- Das Ergebnis ist symmetrisch: `of(a, b) == of(b, a)`.

## Diagonalvariante

Lege `src/main/java/com/example/levenshtein/DiagonalDistance.java` an. Die Klasse stellt bereit:

```java
public static <T> int of(List<T> a, List<T> b)
public static int of(String a, String b)
public static <T> int[][] matrix(List<T> a, List<T> b)
```

`matrix` liefert ein `(n+1) x (m+1)`-Gitter mit `matrix[i][j]` als Distance zwischen den ersten `i` Elementen von `a` und den ersten `j` Elementen von `b`. Das Gitter wird entlang der Anti-Diagonalen `i + j = d` für `d = 0 .. n+m` gefüllt; innerhalb einer Diagonale läuft `i` von `max(0, d - m)` bis `min(n, d)` und `j = d - i`. Jede Zelle hängt nur von `matrix[i-1][j]`, `matrix[i][j-1]` und `matrix[i-1][j-1]` ab, also von bereits gefüllten Diagonalen. Die Randzellen sind `matrix[0][j] = j` und `matrix[i][0] = i`, die übrigen Zellen sind das Minimum aus Löschen (`+1`), Einfügen (`+1`) und Ersetzen (`+0` bei `Objects.equals`, sonst `+1`).

`of(a, b)` gibt `matrix[n][m]` zurück. `of(String, String)` behandelt die Strings als `List<Character>` mit `charAt`-Semantik (UTF-16-Codeunits), damit das Ergebnis mit `LevenshteinDistance.of` übereinstimmt. `null`-Listen und `null`-Elemente werden wie bei `SequenceDistance` behandelt. Für alle Eingaben muss `DiagonalDistance.of(a, b) == SequenceDistance.of(a, b)` gelten.

`LevenshteinDistance.of` darf intern an `SequenceDistance` delegieren; sein beobachtbares Verhalten bleibt gleich.

## Sequenz-Endpunkt

Ergänze `DistanceController` um einen Endpunkt für Sequenzen:

```java
@PostMapping(value = "/distance/sequence", consumes = MediaType.APPLICATION_JSON_VALUE, produces = MediaType.TEXT_PLAIN_VALUE)
public String distanceForSequence(@RequestBody SequenceRequest request)
```

mit dem verschachtelten Record

```java
public record SequenceRequest(List<Object> a, List<Object> b) {}
```

Der Body hat die Form `{"a": [...], "b": [...]}`. Die Antwort ist die Distance als Ganzzahl in `text/plain`, berechnet mit `DiagonalDistance`. Fehlende Felder werden wie leere Sequenzen behandelt; `{}` ergibt `0`.

## Tests

Schreibe `src/test/java/com/example/levenshtein/SequenceDistanceTest.java` mit mindestens diesen Prüfungen:

- `SequenceDistance.of(List.of("k","i","t","t","e","n"), List.of("s","i","t","t","i","n","g")) == 3`
- `SequenceDistance.of(List.of(1, 2, 3), List.of(1, 2, 3, 4)) == 1`
- `SequenceDistance.of(List.of(), List.of(1, 2)) == 2`
- `SequenceDistance.of(null, List.of(1, 2)) == 2`
- `SequenceDistance.of(Arrays.asList("a", null), List.of("a", "b")) == 1`
- Zwei Listen mit einem eigenen Record `record Point(int x, int y) {}`: `[Point(0,0), Point(1,1)]` gegen `[Point(0,0), Point(2,2)]` ergibt `1`.
- Symmetrie für ein nicht-triviales Paar.

Schreibe `src/test/java/com/example/levenshtein/DiagonalDistanceTest.java` mit mindestens diesen Prüfungen:

- `DiagonalDistance.of("kitten", "sitting") == 3`, `of("", "abc") == 3`, `of("abc", "abc") == 0`, `of("abc", "abcdef") == 3`
- `DiagonalDistance.matrix(List.of("a", "b"), List.of("a", "b"))` hat die Dimension `3 x 3` und alle Zellen `{{0,1,2},{1,0,1},{2,1,0}}`.
- `DiagonalDistance.matrix(List.of("k","i","t","t","e","n"), List.of("s","i","t","t","i","n","g"))[6][7] == 3`
- `DiagonalDistance.of(List.of(1, 2, 3), List.of(1)) == 2` und `DiagonalDistance.of((List<String>) null, List.of("a", "b")) == 2`
- `DiagonalDistance.of(Arrays.asList("a", null), List.of("a", "b")) == 1`
- Für die Paare `("kitten","sitting")`, `("", "abc")`, `("flaw","lawn")` sowie für Listen von Integers stimmt `DiagonalDistance.of(a, b)` mit `SequenceDistance.of(a, b)` überein.

Schreibe `src/test/java/com/example/levenshtein/SequenceEndpointTest.java` mit `MockMvc`-Tests für `POST /distance/sequence`:

- Body `{"a":["a","b","c"],"b":["a","x","c"]}` ergibt Status 200, `text/plain` und Body `1`.
- Body `{"a":[1,2,3],"b":[1,2]}` ergibt Body `1`.
- Body `{}` ergibt Body `0`.
- Ein fehlender oder leerer Body ergibt HTTP 400.

Die vorhandenen Tests in `LevenshteinDistanceTest` und `DistanceControllerTest` müssen unverändert grün bleiben. Ändere keine Dateien außerhalb dieses Zielprojekts.
