package com.example.levenshtein;

/**
 * Computes the Levenshtein distance between two strings.
 *
 * <p>The distance is the minimum number of single-character insertions,
 * deletions and substitutions required to transform one string into the other.
 */
public final class LevenshteinDistance {

    private LevenshteinDistance() {
        // utility class
    }

    /**
     * Returns the Levenshtein distance between {@code a} and {@code b}.
     *
     * @param a first string, must not be {@code null}
     * @param b second string, must not be {@code null}
     * @return the minimum number of edit operations
     * @throws IllegalArgumentException if either argument is {@code null}
     */
    public static int of(String a, String b) {
        if (a == null || b == null) {
            throw new IllegalArgumentException("Input strings must not be null");
        }

        int n = a.length();
        int m = b.length();

        // Keep the working row as short as possible.
        if (n > m) {
            return of(b, a);
        }

        int[] previous = new int[n + 1];
        int[] current = new int[n + 1];

        for (int i = 0; i <= n; i++) {
            previous[i] = i;
        }

        for (int j = 1; j <= m; j++) {
            current[0] = j;
            char bChar = b.charAt(j - 1);
            for (int i = 1; i <= n; i++) {
                int cost = (a.charAt(i - 1) == bChar) ? 0 : 1;
                current[i] = Math.min(
                        Math.min(current[i - 1] + 1, previous[i] + 1),
                        previous[i - 1] + cost);
            }
            int[] swap = previous;
            previous = current;
            current = swap;
        }

        return previous[n];
    }
}
