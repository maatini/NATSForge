package com.example.levenshtein;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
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
class SequenceEndpointTest {

    @Autowired
    private MockMvc mockMvc;

    @Test
    @DisplayName("POST /distance/sequence returns 200, text/plain and body 1 for string lists")
    void returnsDistanceForStringLists() throws Exception {
        mockMvc.perform(
                        post("/distance/sequence")
                                .contentType(MediaType.APPLICATION_JSON)
                                .content("{\"a\":[\"a\",\"b\",\"c\"],\"b\":[\"a\",\"x\",\"c\"]}"))
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(MediaType.TEXT_PLAIN))
                .andExpect(content().string("1"));
    }

    @Test
    @DisplayName("POST /distance/sequence returns body 1 for integer lists")
    void returnsDistanceForIntegerLists() throws Exception {
        mockMvc.perform(
                        post("/distance/sequence")
                                .contentType(MediaType.APPLICATION_JSON)
                                .content("{\"a\":[1,2,3],\"b\":[1,2]}"))
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(MediaType.TEXT_PLAIN))
                .andExpect(content().string("1"));
    }

    @Test
    @DisplayName("POST /distance/sequence with empty object returns 0")
    void emptyObjectReturnsZero() throws Exception {
        mockMvc.perform(
                        post("/distance/sequence")
                                .contentType(MediaType.APPLICATION_JSON)
                                .content("{}"))
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(MediaType.TEXT_PLAIN))
                .andExpect(content().string("0"));
    }

    @Test
    @DisplayName("POST /distance/sequence without a body returns HTTP 400")
    void missingBodyReturnsBadRequest() throws Exception {
        mockMvc.perform(
                        post("/distance/sequence")
                                .contentType(MediaType.APPLICATION_JSON))
                .andExpect(status().isBadRequest());
    }

    @Test
    @DisplayName("POST /distance/sequence with an empty body returns HTTP 400")
    void emptyBodyReturnsBadRequest() throws Exception {
        mockMvc.perform(
                        post("/distance/sequence")
                                .contentType(MediaType.APPLICATION_JSON)
                                .content(""))
                .andExpect(status().isBadRequest());
    }
}
