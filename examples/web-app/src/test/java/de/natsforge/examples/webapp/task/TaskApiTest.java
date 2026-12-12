package de.natsforge.examples.webapp.task;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;
import static org.hamcrest.Matchers.containsInAnyOrder;
import static org.hamcrest.Matchers.everyItem;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.notNullValue;
import static org.hamcrest.Matchers.nullValue;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

/**
 * API contract tests for {@code /api/tasks} (ticket "web-app").
 *
 * <p>These tests intentionally talk only HTTP/JSON (plus repository cleanup)
 * so they pin the externally visible contract: six endpoints, status codes
 * 201/204/400/404, field names {@code id,title,description,status,dueDate,
 * createdAt,updatedAt}, status values {@code offen|erledigt}, ProblemDetail
 * error bodies, and the {@code status} / {@code q} list parameters.
 * The {@code test} profile must use an isolated in-memory H2 database
 * ({@code application-test.yml}, {@code create-drop}) so the suite runs
 * deterministically without Docker/PostgreSQL.
 */
@SpringBootTest
@ActiveProfiles("test")
class TaskApiTest {

    private static final long UNKNOWN_ID = 999_999L;
    private static final Pattern ID_PATTERN = Pattern.compile("\"id\"\\s*:\\s*(\\d+)");

    @Autowired
    private WebApplicationContext webApplicationContext;

    @Autowired
    private TaskRepository taskRepository;

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        taskRepository.deleteAllInBatch();
        mockMvc = MockMvcBuilders.webAppContextSetup(webApplicationContext).build();
    }

    // ------------------------------------------------------------------
    // Helpers
    // ------------------------------------------------------------------

    private MvcResult postJson(String json) throws Exception {
        return mockMvc.perform(post("/api/tasks").contentType(MediaType.APPLICATION_JSON).content(json))
                .andReturn();
    }

    private long createTask(String title) throws Exception {
        MvcResult result = postJson("{\"title\":\"" + title + "\"}");
        String body = result.getResponse().getContentAsString();
        Matcher matcher = ID_PATTERN.matcher(body);
        if (!matcher.find()) {
            throw new AssertionError("POST /api/tasks did not return an id, body was: " + body);
        }
        return Long.parseLong(matcher.group(1));
    }

    private long createTaskJson(String json) throws Exception {
        MvcResult result = mockMvc.perform(post("/api/tasks").contentType(MediaType.APPLICATION_JSON).content(json))
                .andExpect(status().isCreated())
                .andReturn();
        String body = result.getResponse().getContentAsString();
        Matcher matcher = ID_PATTERN.matcher(body);
        if (!matcher.find()) {
            throw new AssertionError("POST /api/tasks did not return an id, body was: " + body);
        }
        return Long.parseLong(matcher.group(1));
    }

    // ------------------------------------------------------------------
    // POST /api/tasks
    // ------------------------------------------------------------------

    @Test
    void create_withOnlyTitle_returns201WithDefaultsAndTimestamps() throws Exception {
        mockMvc.perform(post("/api/tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"Milch kaufen\"}"))
                .andExpect(status().isCreated())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_JSON))
                .andExpect(jsonPath("$.id").value(notNullValue()))
                .andExpect(jsonPath("$.title").value("Milch kaufen"))
                .andExpect(jsonPath("$.status").value("offen"))
                .andExpect(jsonPath("$.createdAt").value(notNullValue()))
                .andExpect(jsonPath("$.updatedAt").value(notNullValue()));
    }

    @Test
    void create_withAllFields_persistsAndReturnsThem() throws Exception {
        long id = createTaskJson(
                "{\"title\":\"Bericht schreiben\","
                        + "\"description\":\"Kapitel 3 fertigstellen\","
                        + "\"dueDate\":\"2026-12-20\"}");

        mockMvc.perform(get("/api/tasks/{id}", id))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.id").value((int) id))
                .andExpect(jsonPath("$.title").value("Bericht schreiben"))
                .andExpect(jsonPath("$.description").value("Kapitel 3 fertigstellen"))
                .andExpect(jsonPath("$.status").value("offen"))
                .andExpect(jsonPath("$.dueDate").value("2026-12-20"))
                .andExpect(jsonPath("$.createdAt").value(notNullValue()))
                .andExpect(jsonPath("$.updatedAt").value(notNullValue()));
    }

    @Test
    void create_withExactlyMaxLengthTitleAndDescription_isAccepted() throws Exception {
        String title = "x".repeat(200);
        String description = "y".repeat(2000);

        mockMvc.perform(post("/api/tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"" + title + "\",\"description\":\"" + description + "\"}"))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.title").value(title))
                .andExpect(jsonPath("$.description").value(description));
    }

    // ------------------------------------------------------------------
    // Validation -> 400 ProblemDetail
    // ------------------------------------------------------------------

    @Test
    void create_withEmptyTitle_returns400ProblemDetail() throws Exception {
        mockMvc.perform(post("/api/tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400))
                .andExpect(jsonPath("$.title").value(notNullValue()));
    }

    @Test
    void create_withBlankTitle_returns400() throws Exception {
        mockMvc.perform(post("/api/tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"   \"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));
    }

    @Test
    void create_withoutTitle_returns400() throws Exception {
        mockMvc.perform(post("/api/tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));
    }

    @Test
    void create_withTooLongTitle_returns400() throws Exception {
        String title = "x".repeat(201);
        mockMvc.perform(post("/api/tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"" + title + "\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));
    }

    @Test
    void create_withTooLongDescription_returns400() throws Exception {
        String description = "y".repeat(2001);
        mockMvc.perform(post("/api/tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"Ok\",\"description\":\"" + description + "\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));
    }

    @Test
    void create_withInvalidDueDateFormat_returns400() throws Exception {
        mockMvc.perform(post("/api/tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"Ok\",\"dueDate\":\"20.12.2026\"}"))
                .andExpect(status().isBadRequest());
    }

    @Test
    void create_withInvalidRequests_persistsNothing() throws Exception {
        postJson("{\"title\":\"\"}");
        mockMvc.perform(get("/api/tasks"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").value(hasSize(0)));
    }

    // ------------------------------------------------------------------
    // GET list / detail
    // ------------------------------------------------------------------

    @Test
    void list_whenEmpty_returnsEmptyArray() throws Exception {
        mockMvc.perform(get("/api/tasks"))
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_JSON))
                .andExpect(jsonPath("$").value(hasSize(0)));
    }

    @Test
    void list_returnsAllCreatedTasks() throws Exception {
        createTask("Erste Aufgabe");
        createTask("Zweite Aufgabe");

        mockMvc.perform(get("/api/tasks"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").value(hasSize(2)))
                .andExpect(jsonPath("$[*].title").value(containsInAnyOrder("Erste Aufgabe", "Zweite Aufgabe")))
                .andExpect(jsonPath("$[*].status").value(everyItem(org.hamcrest.Matchers.is("offen"))));
    }

    @Test
    void getById_withUnknownId_returns404ProblemDetail() throws Exception {
        mockMvc.perform(get("/api/tasks/{id}", UNKNOWN_ID))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.status").value(404))
                .andExpect(jsonPath("$.title").value(notNullValue()));
    }

    // ------------------------------------------------------------------
    // PUT /api/tasks/{id}
    // ------------------------------------------------------------------

    @Test
    void update_replacesTitleDescriptionAndDueDate() throws Exception {
        long id = createTaskJson("{\"title\":\"Alt\",\"description\":\"alt\",\"dueDate\":\"2026-12-20\"}");

        mockMvc.perform(put("/api/tasks/{id}", id)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"Neu\",\"description\":\"neu beschrieben\",\"dueDate\":\"2027-01-15\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.id").value((int) id))
                .andExpect(jsonPath("$.title").value("Neu"))
                .andExpect(jsonPath("$.description").value("neu beschrieben"))
                .andExpect(jsonPath("$.dueDate").value("2027-01-15"))
                .andExpect(jsonPath("$.status").value("offen"))
                .andExpect(jsonPath("$.createdAt").value(notNullValue()))
                .andExpect(jsonPath("$.updatedAt").value(notNullValue()));

        mockMvc.perform(get("/api/tasks/{id}", id))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.title").value("Neu"))
                .andExpect(jsonPath("$.dueDate").value("2027-01-15"));
    }

    @Test
    void update_withUnknownId_returns404() throws Exception {
        mockMvc.perform(put("/api/tasks/{id}", UNKNOWN_ID)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"Egal\"}"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.status").value(404));
    }

    @Test
    void update_withEmptyTitle_returns400AndLeavesTaskUnchanged() throws Exception {
        long id = createTask("Unveraendert");

        mockMvc.perform(put("/api/tasks/{id}", id)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));

        mockMvc.perform(get("/api/tasks/{id}", id))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.title").value("Unveraendert"));
    }

    @Test
    void update_doesNotResetStatus() throws Exception {
        long id = createTask("Status bleibt");
        mockMvc.perform(patch("/api/tasks/{id}/status", id)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"erledigt\"}"))
                .andExpect(status().isOk());

        mockMvc.perform(put("/api/tasks/{id}", id)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"Umbenannt\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("erledigt"));
    }

    // ------------------------------------------------------------------
    // PATCH /api/tasks/{id}/status
    // ------------------------------------------------------------------

    @Test
    void patchStatus_toErledigtAndBackToOffen() throws Exception {
        long id = createTask("Erledigen");

        mockMvc.perform(patch("/api/tasks/{id}/status", id)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"erledigt\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.id").value((int) id))
                .andExpect(jsonPath("$.status").value("erledigt"));

        mockMvc.perform(patch("/api/tasks/{id}/status", id)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"offen\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("offen"));
    }

    @Test
    void patchStatus_withUnknownId_returns404() throws Exception {
        mockMvc.perform(patch("/api/tasks/{id}/status", UNKNOWN_ID)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"erledigt\"}"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.status").value(404));
    }

    @Test
    void patchStatus_withUnknownStatus_returns400() throws Exception {
        long id = createTask("Falscher Status");

        mockMvc.perform(patch("/api/tasks/{id}/status", id)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"in-arbeit\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));

        mockMvc.perform(get("/api/tasks/{id}", id))
                .andExpect(jsonPath("$.status").value("offen"));
    }

    @Test
    void patchStatus_withoutStatus_returns400() throws Exception {
        long id = createTask("Kein Status");

        mockMvc.perform(patch("/api/tasks/{id}/status", id)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));
    }

    // ------------------------------------------------------------------
    // DELETE /api/tasks/{id}
    // ------------------------------------------------------------------

    @Test
    void delete_returns204AndTaskIsGone() throws Exception {
        long id = createTask("Zu loeschen");

        mockMvc.perform(delete("/api/tasks/{id}", id))
                .andExpect(status().isNoContent());

        mockMvc.perform(get("/api/tasks/{id}", id))
                .andExpect(status().isNotFound());

        mockMvc.perform(get("/api/tasks"))
                .andExpect(jsonPath("$").value(hasSize(0)));
    }

    @Test
    void delete_withUnknownId_returns404() throws Exception {
        mockMvc.perform(delete("/api/tasks/{id}", UNKNOWN_ID))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.status").value(404));
    }

    // ------------------------------------------------------------------
    // Filter (status) and search (q)
    // ------------------------------------------------------------------

    private void seedFilterTasks() throws Exception {
        long offen = createTask("Milch kaufen");
        long erledigt = createTask("Rechnung bezahlen");
        mockMvc.perform(patch("/api/tasks/{id}/status", erledigt)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"erledigt\"}"))
                .andExpect(status().isOk());
        // keep ids referenced so helper intent is clear
        org.junit.jupiter.api.Assertions.assertNotEquals(offen, erledigt);
    }

    @Test
    void list_filterByStatusOffen_returnsOnlyOffenTasks() throws Exception {
        seedFilterTasks();

        mockMvc.perform(get("/api/tasks").param("status", "offen"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").value(hasSize(1)))
                .andExpect(jsonPath("$[0].title").value("Milch kaufen"))
                .andExpect(jsonPath("$[0].status").value("offen"));
    }

    @Test
    void list_filterByStatusErledigt_returnsOnlyErledigtTasks() throws Exception {
        seedFilterTasks();

        mockMvc.perform(get("/api/tasks").param("status", "erledigt"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").value(hasSize(1)))
                .andExpect(jsonPath("$[0].title").value("Rechnung bezahlen"))
                .andExpect(jsonPath("$[0].status").value("erledigt"));
    }

    @Test
    void list_withUnknownStatusFilter_returns400() throws Exception {
        mockMvc.perform(get("/api/tasks").param("status", "archiviert"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.status").value(400));
    }

    @Test
    void list_searchByQ_matchesSubstringCaseInsensitively() throws Exception {
        createTask("Buy Milk");
        createTask("Buy bread");
        createTask("Call the plumber");

        mockMvc.perform(get("/api/tasks").param("q", "milk"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").value(hasSize(1)))
                .andExpect(jsonPath("$[0].title").value("Buy Milk"));

        mockMvc.perform(get("/api/tasks").param("q", "MILK"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").value(hasSize(1)))
                .andExpect(jsonPath("$[0].title").value("Buy Milk"));

        mockMvc.perform(get("/api/tasks").param("q", "buy"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").value(hasSize(2)));
    }

    @Test
    void list_searchWithoutMatch_returnsEmptyArray() throws Exception {
        createTask("Vorhandene Aufgabe");

        mockMvc.perform(get("/api/tasks").param("q", "gibtesnicht"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").value(hasSize(0)));
    }

    @Test
    void list_combinedStatusAndSearch_appliesBothFilters() throws Exception {
        seedFilterTasks();
        createTask("Milchshake trinken");

        mockMvc.perform(get("/api/tasks").param("status", "offen").param("q", "milch"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").value(hasSize(2)))
                .andExpect(jsonPath("$[*].title")
                        .value(containsInAnyOrder("Milch kaufen", "Milchshake trinken")));

        mockMvc.perform(get("/api/tasks").param("status", "erledigt").param("q", "milch"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").value(hasSize(0)));
    }

    @Test
    void create_optionalDescriptionAndDueDateMayBeNull() throws Exception {
        mockMvc.perform(post("/api/tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"title\":\"Nur Titel\",\"description\":null,\"dueDate\":null}"))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.description").value(nullValue()))
                .andExpect(jsonPath("$.dueDate").value(nullValue()));
    }
}
