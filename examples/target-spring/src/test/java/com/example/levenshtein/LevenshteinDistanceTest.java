package com.example.levenshtein;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

/**
 * Unit tests for the pure Levenshtein distance function.
 *
 * <p>The distance is the minimum number of single-character insertions,
 * deletions and substitutions required to turn one string into the other.
 */
class LevenshteinDistanceTest {

    @Test
    @DisplayName("kitten -> sitting requires 3 edits")
    void kittenToSitting() {
        assertEquals(3, LevenshteinDistance.of("kitten", "sitting"));
    }

    @Test
    @DisplayName("empty source to abc requires 3 insertions")
    void emptyToAbc() {
        assertEquals(3, LevenshteinDistance.of("", "abc"));
    }

    @Test
    @DisplayName("identical strings have distance 0")
    void identicalStrings() {
        assertEquals(0, LevenshteinDistance.of("abc", "abc"));
    }

    @Test
    @DisplayName("abc to empty requires 3 deletions")
    void abcToEmpty() {
        assertEquals(3, LevenshteinDistance.of("abc", ""));
    }

    @Test
    @DisplayName("both empty strings have distance 0")
    void bothEmpty() {
        assertEquals(0, LevenshteinDistance.of("", ""));
    }

    @Test
    @DisplayName("distance is symmetric")
    void symmetric() {
        assertEquals(
                LevenshteinDistance.of("kitten", "sitting"),
                LevenshteinDistance.of("sitting", "kitten"));
        assertEquals(
                LevenshteinDistance.of("", "abc"),
                LevenshteinDistance.of("abc", ""));
    }

    @Test
    @DisplayName("strings of different length are handled")
    void differentLengths() {
        // "abc" -> "abcdef" needs three insertions
        assertEquals(3, LevenshteinDistance.of("abc", "abcdef"));
        // "abcdef" -> "abc" needs three deletions
        assertEquals(3, LevenshteinDistance.of("abcdef", "abc"));
    }

    @Test
    @DisplayName("single-character substitution costs 1")
    void singleSubstitution() {
        assertEquals(1, LevenshteinDistance.of("a", "b"));
    }

    @Test
    @DisplayName("single-character insertion/deletion costs 1")
    void singleInsertionDeletion() {
        assertEquals(1, LevenshteinDistance.of("a", "ab"));
        assertEquals(1, LevenshteinDistance.of("ab", "a"));
    }

    @ParameterizedTest(name = "of(\"{0}\", \"{1}\") == {2}")
    @CsvSource({
        "flaw, lawn, 2",
        "book, back, 2",
        "saturday, sunday, 3",
        "gumbo, gambol, 2",
        "hello, hello, 0"
    })
    @DisplayName("well-known reference distances")
    void referenceDistances(String a, String b, int expected) {
        assertEquals(expected, LevenshteinDistance.of(a, b));
        assertEquals(expected, LevenshteinDistance.of(b, a));
    }
}
