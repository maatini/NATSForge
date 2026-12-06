package com.example.levenshtein;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

class DiagonalDistanceTest {

    private static List<Character> chars(String s) {
        List<Character> result = new ArrayList<>(s.length());
        for (int i = 0; i < s.length(); i++) {
            result.add(s.charAt(i));
        }
        return result;
    }

    @Test
    @DisplayName("kitten -> sitting requires 3 edits")
    void kittenToSitting() {
        assertEquals(3, DiagonalDistance.of("kitten", "sitting"));
    }

    @Test
    @DisplayName("empty source -> abc requires 3 insertions")
    void emptyToAbc() {
        assertEquals(3, DiagonalDistance.of("", "abc"));
    }

    @Test
    @DisplayName("identical strings require no edits")
    void identicalStrings() {
        assertEquals(0, DiagonalDistance.of("abc", "abc"));
    }

    @Test
    @DisplayName("strings of differing length are handled correctly")
    void differingLengths() {
        assertEquals(3, DiagonalDistance.of("abc", "abcdef"));
    }

    @Test
    @DisplayName("matrix of identical two-element sequences is 3x3 and fully populated")
    void matrixForIdenticalSequences() {
        int[][] matrix = DiagonalDistance.matrix(List.of("a", "b"), List.of("a", "b"));

        assertEquals(3, matrix.length, "expected 3 rows");
        for (int i = 0; i < 3; i++) {
            assertEquals(3, matrix[i].length, "expected 3 columns in row " + i);
        }
        assertArrayEquals(new int[] {0, 1, 2}, matrix[0]);
        assertArrayEquals(new int[] {1, 0, 1}, matrix[1]);
        assertArrayEquals(new int[] {2, 1, 0}, matrix[2]);
    }

    @Test
    @DisplayName("matrix cell [6][7] for kitten/sitting equals 3")
    void matrixCornerForKittenSitting() {
        int[][] matrix =
                DiagonalDistance.matrix(
                        List.of("k", "i", "t", "t", "e", "n"),
                        List.of("s", "i", "t", "t", "i", "n", "g"));

        assertEquals(6 + 1, matrix.length);
        assertEquals(7 + 1, matrix[6].length);
        assertEquals(3, matrix[6][7]);
    }

    @Test
    @DisplayName("integer lists are supported")
    void integerLists() {
        assertEquals(2, DiagonalDistance.of(List.of(1, 2, 3), List.of(1)));
    }

    @Test
    @DisplayName("null list is treated as empty")
    void nullListIsEmpty() {
        assertEquals(2, DiagonalDistance.of((List<String>) null, List.of("a", "b")));
    }

    @Test
    @DisplayName("null elements are compared with Objects.equals")
    void nullElements() {
        assertEquals(1, DiagonalDistance.of(Arrays.asList("a", null), List.of("a", "b")));
    }

    @Test
    @DisplayName("agrees with SequenceDistance for kitten/sitting")
    void agreesWithSequenceDistanceKittenSitting() {
        assertEquals(
                SequenceDistance.of(chars("kitten"), chars("sitting")),
                DiagonalDistance.of("kitten", "sitting"));
    }

    @Test
    @DisplayName("agrees with SequenceDistance for empty vs abc")
    void agreesWithSequenceDistanceEmptyAbc() {
        assertEquals(
                SequenceDistance.of(chars(""), chars("abc")),
                DiagonalDistance.of("", "abc"));
    }

    @Test
    @DisplayName("agrees with SequenceDistance for flaw/lawn")
    void agreesWithSequenceDistanceFlawLawn() {
        assertEquals(
                SequenceDistance.of(chars("flaw"), chars("lawn")),
                DiagonalDistance.of("flaw", "lawn"));
    }

    @Test
    @DisplayName("agrees with SequenceDistance for integer lists")
    void agreesWithSequenceDistanceIntegers() {
        List<Integer> a = List.of(10, 20, 30, 40);
        List<Integer> b = List.of(10, 25, 30);
        assertEquals(SequenceDistance.of(a, b), DiagonalDistance.of(a, b));
    }
}
