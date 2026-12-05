package com.example.levenshtein;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

class LevenshteinDistanceTest {

    @Test
    @DisplayName("kitten -> sitting requires 3 edits")
    void kittenToSitting() {
        assertEquals(3, LevenshteinDistance.of("kitten", "sitting"));
    }

    @Test
    @DisplayName("empty source -> abc requires 3 insertions")
    void emptyToAbc() {
        assertEquals(3, LevenshteinDistance.of("", "abc"));
    }

    @Test
    @DisplayName("identical strings require no edits")
    void identicalStrings() {
        assertEquals(0, LevenshteinDistance.of("abc", "abc"));
    }

    @Test
    @DisplayName("abc -> empty requires 3 deletions")
    void abcToEmpty() {
        assertEquals(3, LevenshteinDistance.of("abc", ""));
    }

    @Test
    @DisplayName("two empty strings require no edits")
    void bothEmpty() {
        assertEquals(0, LevenshteinDistance.of("", ""));
    }

    @Test
    @DisplayName("strings of differing length are handled correctly")
    void differingLengths() {
        assertEquals(3, LevenshteinDistance.of("abc", "abcdef"));
    }

    @Test
    @DisplayName("distance is symmetric")
    void symmetric() {
        assertEquals(
                LevenshteinDistance.of("kitten", "sitting"),
                LevenshteinDistance.of("sitting", "kitten"));
    }
}
