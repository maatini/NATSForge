package com.example.levenshtein;

import static org.springframework.http.MediaType.TEXT_PLAIN;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.test.web.servlet.MockMvc;

/**
 * HTTP/controller tests for {@code GET /distance}.
 *
 * <p>A successful request responds with the distance as plain text; a request
 * missing one of the required parameters is rejected with HTTP 400.
 */
@WebMvcTest(DistanceController.class)
class DistanceControllerTest {

    @Autowired
    private MockMvc mockMvc;

    @Test
    @DisplayName("GET /distance?a=kitten&b=sitting returns 200 and body 3")
    void kittenAndSitting() throws Exception {
        mockMvc.perform(get("/distance").param("a", "kitten").param("b", "sitting"))
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(TEXT_PLAIN))
                .andExpect(content().string("3"));
    }

    @Test
    @DisplayName("GET /distance?a=abc&b=abc returns 200 and body 0")
    void identicalStringsReturnZero() throws Exception {
        mockMvc.perform(get("/distance").param("a", "abc").param("b", "abc"))
                .andExpect(status().isOk())
                .andExpect(content().string("0"));
    }

    @Test
    @DisplayName("GET /distance?a=&b=abc treats empty strings and returns 200 and body 3")
    void emptyStringIsAValidParameter() throws Exception {
        mockMvc.perform(get("/distance").param("a", "").param("b", "abc"))
                .andExpect(status().isOk())
                .andExpect(content().string("3"));
    }

    @Test
    @DisplayName("GET /distance without parameter b returns 400")
    void missingParameterB() throws Exception {
        mockMvc.perform(get("/distance").param("a", "kitten"))
                .andExpect(status().isBadRequest());
    }

    @Test
    @DisplayName("GET /distance without parameter a returns 400")
    void missingParameterA() throws Exception {
        mockMvc.perform(get("/distance").param("b", "kitten"))
                .andExpect(status().isBadRequest());
    }

    @Test
    @DisplayName("GET /distance without any parameters returns 400")
    void missingBothParameters() throws Exception {
        mockMvc.perform(get("/distance"))
                .andExpect(status().isBadRequest());
    }
}
