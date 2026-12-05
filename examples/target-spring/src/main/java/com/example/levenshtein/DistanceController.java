package com.example.levenshtein;

import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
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
}
