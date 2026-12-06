package com.example.levenshtein;

import java.util.List;
import java.util.Objects;

/**
 * Computes the Levenshtein distance between two arbitrary sequences of objects.
 *
 * <p>Elements are compared with {@link Objects#equals(Object, Object)}, so
 * {@code null} elements and value objects such as records are supported.
 */
public final class SequenceDistance {

    private SequenceDistance() {
        // Utility class.
    }

    /**
     * Returns the Levenshtein distance between {@code a} and {@code b}.
     *
     * <p>A {@code null} list is treated as an empty list. Insertions, deletions
     * and substitutions each cost one edit. The computation runs in
     * {@code O(n*m)} time and {@code O(min(n,m))} extra space.
     *
     * @param a first sequence
     * @param b second sequence
     * @return the minimum number of edits required to turn {@code a} into {@code b}
     */
    public static <T> int of(List<T> a, List<T> b) {
        List<T> source = a == null ? List.of() : a;
        List<T> target = b == null ? List.of() : b;

        // Index the rolling row by the shorter list to minimise memory.
        if (source.size() > target.size()) {
            List<T> swap = source;
            source = target;
            target = swap;
        }

        int n = source.size();
        int m = target.size();

        int[] previous = new int[n + 1];
        int[] current = new int[n + 1];
        for (int i = 0; i <= n; i++) {
            previous[i] = i;
        }

        for (int j = 1; j <= m; j++) {
            current[0] = j;
            T targetElement = target.get(j - 1);
            for (int i = 1; i <= n; i++) {
                int substitutionCost = Objects.equals(source.get(i - 1), targetElement) ? 0 : 1;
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
