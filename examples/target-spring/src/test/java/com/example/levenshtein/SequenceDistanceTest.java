package com.example.levenshtein;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.Arrays;
import java.util.List;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

class SequenceDistanceTest {

    private record Point(int x, int y) {
    }

    @Test
    @DisplayName("kitten -> sitting requires 3 edits for character lists")
    void kittenToSitting() {
        assertEquals(
                3,
                SequenceDistance.of(
                        List.of("k", "i", "t", "t", "e", "n"),
                        List.of("s", "i", "t", "t", "i", "n", "g")));
    }

    @Test
    @DisplayName("appending one element requires a single insertion")
    void oneInsertion() {
        assertEquals(1, SequenceDistance.of(List.of(1, 2, 3), List.of(1, 2, 3, 4)));
    }

    @Test
    @DisplayName("empty list vs two elements requires two insertions")
    void emptyVersusTwo() {
        assertEquals(2, SequenceDistance.of(List.of(), List.of(1, 2)));
    }

    @Test
    @DisplayName("null list is treated as empty")
    void nullListIsEmpty() {
        assertEquals(2, SequenceDistance.of(null, List.of(1, 2)));
    }

    @Test
    @DisplayName("null elements are compared with Objects.equals")
    void nullElements() {
        assertEquals(1, SequenceDistance.of(Arrays.asList("a", null), List.of("a", "b")));
    }

    @Test
    @DisplayName("records with equals are compared by value")
    void recordsWithEquals() {
        assertEquals(
                1,
                SequenceDistance.of(
                        List.of(new Point(0, 0), new Point(1, 1)),
                        List.of(new Point(0, 0), new Point(2, 2))));
    }

    @Test
    @DisplayName("distance is symmetric for a non-trivial pair")
    void symmetric() {
        List<String> a = List.of("k", "i", "t", "t", "e", "n");
        List<String> b = List.of("s", "i", "t", "t", "i", "n", "g");
        assertEquals(SequenceDistance.of(a, b), SequenceDistance.of(b, a));
    }
}
