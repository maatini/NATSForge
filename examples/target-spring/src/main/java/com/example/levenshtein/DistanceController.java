package com.example.levenshtein;

import java.util.List;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * HTTP endpoint exposing the Levenshtein distance.
 */
@RestController
public class DistanceController {

    /**
     * Returns the Levenshtein distance between the two query parameters as plain text.
     *
     * <p>A missing {@code a} or {@code b} parameter results in HTTP 400.
     *
     * @param a first string
     * @param b second string
     * @return the distance rendered as an integer in {@code text/plain}
     */
    @GetMapping(value = "/distance", produces = MediaType.TEXT_PLAIN_VALUE)
    public String distance(@RequestParam String a, @RequestParam String b) {
        return String.valueOf(LevenshteinDistance.of(a, b));
    }

    /**
     * Returns the Levenshtein distance between two JSON sequences as plain text.
     *
     * <p>The request body has the form {@code {"a": [...], "b": [...]}}.
     * Missing fields are treated as empty sequences, so {@code {}} yields
     * {@code 0}. A missing or empty body results in HTTP 400.
     *
     * @param request the sequences to compare
     * @return the distance rendered as an integer in {@code text/plain}
     */
    @PostMapping(
            value = "/distance/sequence",
            consumes = MediaType.APPLICATION_JSON_VALUE,
            produces = MediaType.TEXT_PLAIN_VALUE)
    public String distanceForSequence(@RequestBody SequenceRequest request) {
        return String.valueOf(DiagonalDistance.of(request.a(), request.b()));
    }

    /**
     * Request body for the sequence endpoint; either field may be absent.
     *
     * @param a first sequence
     * @param b second sequence
     */
    public record SequenceRequest(List<Object> a, List<Object> b) {
    }
}
