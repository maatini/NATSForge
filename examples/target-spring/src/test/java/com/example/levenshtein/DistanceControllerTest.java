package com.example.levenshtein;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;

@SpringBootTest
@AutoConfigureMockMvc
class DistanceControllerTest {

    @Autowired
    private MockMvc mockMvc;

    @Test
    @DisplayName("GET /distance?a=kitten&b=sitting returns 200 and body 3 as text/plain")
    void returnsDistanceForValidParameters() throws Exception {
        mockMvc.perform(get("/distance").param("a", "kitten").param("b", "sitting"))
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(MediaType.TEXT_PLAIN))
                .andExpect(content().string("3"));
    }

    @Test
    @DisplayName("missing parameter b is rejected with HTTP 400")
    void missingParameterReturnsBadRequest() throws Exception {
        mockMvc.perform(get("/distance").param("a", "kitten"))
                .andExpect(status().isBadRequest());
    }
}
