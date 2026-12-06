package com.example.levenshtein;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

/**
 * Computes the Levenshtein distance by filling the dynamic-programming grid
 * along its anti-diagonals.
 *
 * <p>Cell {@code (i, j)} only depends on the already filled cells
 * {@code (i-1, j)}, {@code (i, j-1)} and {@code (i-1, j-1)}, so every cell of a
 * diagonal {@code i + j = d} can be computed from the preceding diagonals.
 */
public final class DiagonalDistance {

    private DiagonalDistance() {
        // Utility class.
    }

    /**
     * Returns the distance grid for the two sequences.
     *
     * <p>The result has dimensions {@code (n+1) x (m+1)} where {@code n} and
     * {@code m} are the sequence sizes; {@code matrix[i][j]} is the distance
     * between the first {@code i} elements of {@code a} and the first
     * {@code j} elements of {@code b}. A {@code null} list is treated as empty.
     *
     * @param a first sequence
     * @param b second sequence
     * @return the fully populated distance grid
     */
    public static <T> int[][] matrix(List<T> a, List<T> b) {
        List<T> x = a == null ? List.of() : a;
        List<T> y = b == null ? List.of() : b;
        int n = x.size();
        int m = y.size();

        int[][] matrix = new int[n + 1][m + 1];
        for (int i = 0; i <= n; i++) {
            matrix[i][0] = i;
        }
        for (int j = 0; j <= m; j++) {
            matrix[0][j] = j;
        }

        for (int d = 1; d <= n + m; d++) {
            int start = Math.max(0, d - m);
            int end = Math.min(n, d);
            for (int i = start; i <= end; i++) {
                int j = d - i;
                if (i >= 1 && j >= 1) {
                    int substitutionCost = Objects.equals(x.get(i - 1), y.get(j - 1)) ? 0 : 1;
                    int deletion = matrix[i - 1][j] + 1;
                    int insertion = matrix[i][j - 1] + 1;
                    int substitution = matrix[i - 1][j - 1] + substitutionCost;
                    matrix[i][j] = Math.min(Math.min(deletion, insertion), substitution);
                }
            }
        }

        return matrix;
    }

    /**
     * Returns the Levenshtein distance between the two sequences.
     *
     * <p>A {@code null} list is treated as an empty list.
     *
     * @param a first sequence
     * @param b second sequence
     * @return the edit distance
     */
    public static <T> int of(List<T> a, List<T> b) {
        List<T> x = a == null ? List.of() : a;
        List<T> y = b == null ? List.of() : b;
        return matrix(x, y)[x.size()][y.size()];
    }

    /**
     * Returns the Levenshtein distance between two strings.
     *
     * <p>Strings are compared by {@code charAt} semantics (UTF-16 code units),
     * matching {@link LevenshteinDistance#of(String, String)}. A {@code null}
     * argument is treated as the empty string.
     *
     * @param a first string
     * @param b second string
     * @return the edit distance
     */
    public static int of(String a, String b) {
        return of(characters(a == null ? "" : a), characters(b == null ? "" : b));
    }

    private static List<Character> characters(String s) {
        List<Character> result = new ArrayList<>(s.length());
        for (int i = 0; i < s.length(); i++) {
            result.add(s.charAt(i));
        }
        return result;
    }
}
