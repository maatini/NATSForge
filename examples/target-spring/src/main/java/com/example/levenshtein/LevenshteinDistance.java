package com.example.levenshtein;

/**
 * Computes the Levenshtein distance between two strings.
 *
 * <p>The distance is the minimum number of single-character insertions,
 * deletions, or substitutions required to transform one string into the other.
 */
public final class LevenshteinDistance {

    private LevenshteinDistance() {
        // Utility class.
    }

    /**
     * Returns the Levenshtein distance between {@code a} and {@code b}.
     *
     * <p>A {@code null} argument is treated as the empty string.
     *
     * @param a first string
     * @param b second string
     * @return the minimum number of edits required to turn {@code a} into {@code b}
     */
    public static int of(String a, String b) {
        String source = a == null ? "" : a;
        String target = b == null ? "" : b;

        if (source.equals(target)) {
            return 0;
        }
        if (source.isEmpty()) {
            return target.length();
        }
        if (target.isEmpty()) {
            return source.length();
        }

        // Index the rolling row by the shorter string to minimise memory.
        if (source.length() > target.length()) {
            String swap = source;
            source = target;
            target = swap;
        }

        int n = source.length();
        int m = target.length();

        int[] previous = new int[n + 1];
        int[] current = new int[n + 1];
        for (int i = 0; i <= n; i++) {
            previous[i] = i;
        }

        for (int j = 1; j <= m; j++) {
            current[0] = j;
            char targetChar = target.charAt(j - 1);
            for (int i = 1; i <= n; i++) {
                int substitutionCost = source.charAt(i - 1) == targetChar ? 0 : 1;
                int deletion = previous[i] + 1;
                int insertion = current[i - 1] + 1;
                int substitution = previous[i - 1] + substitutionCost;
                current[i] = Math.min(Math.min(deletion, insertion), substitution);
            }
            int[] swap = previous;
            previous = current;
            current = swap;
        }

        return previous[n];
    }
}
