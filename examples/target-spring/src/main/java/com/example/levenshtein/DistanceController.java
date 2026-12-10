package com.example.levenshtein;

import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class DistanceController {

    @GetMapping(value = "/distance", produces = MediaType.TEXT_PLAIN_VALUE)
    public String distance(@RequestParam("a") String a, @RequestParam("b") String b) {
        return String.valueOf(LevenshteinDistance.of(a, b));
    }
}
