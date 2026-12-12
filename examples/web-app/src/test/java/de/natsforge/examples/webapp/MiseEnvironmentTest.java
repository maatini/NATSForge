package de.natsforge.examples.webapp;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;

/**
 * Acceptance tests for the root-level mise environment (ticket
 * "erstelle eine MISE-Umgebung für das Projekt").
 *
 * <p>The plan pins exactly one new file, {@code mise.toml} at the repository
 * root, with Java 21 and Node 22 under {@code [tools]} and thin {@code [tasks]}
 * wrappers around the commands already documented in the README (Docker
 * Compose, the Maven wrapper and {@code npm --prefix frontend ...}).
 * PostgreSQL (via {@code compose.yaml}) and Maven (via {@code ./mvnw}) must
 * NOT become second sources of truth managed by mise.
 *
 * <p>These tests read the project files only; they never execute the dev
 * tasks themselves (no Docker, no servers). The single binary-dependent check
 * ({@code mise tasks ls}) is skipped via {@link Assumptions} when no mise
 * binary is available, as specified by the plan.
 */
class MiseEnvironmentTest {

    private static final Path ROOT = Path.of(System.getProperty("user.dir")).toAbsolutePath();
    private static final Path MISE_TOML = ROOT.resolve("mise.toml");

    private static final Pattern SECTION_HEADER =
            Pattern.compile("(?m)^\\s*\\[([^\\]]+)]\\s*(?:#.*)?$");
    private static final Pattern QUOTED = Pattern.compile("\"([^\"]*)\"");

    // ------------------------------------------------------------------
    // Helpers
    // ------------------------------------------------------------------

    private String requireMiseToml() throws IOException {
        assertTrue(Files.isRegularFile(MISE_TOML),
                "mise.toml must exist at the repository root (" + MISE_TOML
                        + ") as the single mise entry point");
        return Files.readString(MISE_TOML, StandardCharsets.UTF_8);
    }

    private String readProjectFile(String name) throws IOException {
        Path path = ROOT.resolve(name);
        assertTrue(Files.isRegularFile(path), name + " must exist at the repository root");
        return Files.readString(path, StandardCharsets.UTF_8);
    }

    /** Collapses all whitespace runs (incl. line continuations of TOML arrays). */
    private static String normalize(String text) {
        return text.replaceAll("\\s+", " ").trim();
    }

    private static String stripQuotes(String value) {
        String trimmed = value.trim();
        if (trimmed.length() >= 2
                && ((trimmed.startsWith("\"") && trimmed.endsWith("\""))
                        || (trimmed.startsWith("'") && trimmed.endsWith("'")))) {
            return trimmed.substring(1, trimmed.length() - 1);
        }
        return trimmed;
    }

    /** Body of a {@code [section]} (up to the next header), or "" if absent. */
    private static String sectionBody(String toml, String section) {
        Matcher headers = SECTION_HEADER.matcher(toml);
        int start = -1;
        int end = toml.length();
        while (headers.find()) {
            String name = headers.group(1).trim();
            if (name.equals(section)) {
                start = headers.end();
            } else if (start >= 0) {
                end = headers.start();
                break;
            }
        }
        return start >= 0 ? toml.substring(start, end) : "";
    }

    private static boolean hasSection(String toml, String section) {
        Matcher headers = SECTION_HEADER.matcher(toml);
        while (headers.find()) {
            if (headers.group(1).trim().equals(section)) {
                return true;
            }
        }
        return false;
    }

    /**
     * Parses the {@code [tools]} entries into tool-name -&gt; version-string.
     * Handles {@code java = "21"}, {@code java = { version = "21" }} and
     * multi-line tables/arrays (first quoted token after {@code =} wins).
     */
    private static Map<String, String> parseTools(String toml) {
        Map<String, String> tools = new LinkedHashMap<>();
        String body = sectionBody(toml, "tools");
        if (body.isEmpty()) {
            return tools;
        }
        // Join continuation lines of multi-line values onto their key line.
        String joined = body.replaceAll("(^|[^\\w])\\n\\s+(?=[\"'\\]])\\s*", "$1 ");
        for (String rawLine : joined.split("\\R")) {
            String line = rawLine.trim();
            if (line.isEmpty() || line.startsWith("#")) {
                continue;
            }
            Matcher entry = Pattern.compile("^([A-Za-z0-9_.\\-]+)\\s*=\\s*(.+)$").matcher(line);
            if (!entry.matches()) {
                continue;
            }
            String tool = stripQuotes(entry.group(1)).trim();
            Matcher quoted = QUOTED.matcher(entry.group(2));
            if (quoted.find()) {
                tools.put(tool, quoted.group(1));
            } else {
                // Unquoted pin such as `java = 21`.
                tools.put(tool, entry.group(2).replaceAll("[,\\[\\]{}#].*$", "").trim());
            }
        }
        return tools;
    }

    /**
     * Parses mise tasks into task-name -&gt; normalized body text, covering both
     * {@code [tasks.<name>]} subtables ({@code run = "..."} or arrays) and
     * inline {@code <name> = { run = "..." }} entries under {@code [tasks]}.
     */
    private static Map<String, String> parseTasks(String toml) {
        Map<String, String> tasks = new LinkedHashMap<>();

        // Form 1: [tasks.<name>] subtables.
        Matcher headers = SECTION_HEADER.matcher(toml);
        List<int[]> spans = new ArrayList<>();
        List<String> names = new ArrayList<>();
        while (headers.find()) {
            spans.add(new int[] {headers.start(), headers.end()});
            names.add(headers.group(1).trim());
        }
        for (int i = 0; i < names.size(); i++) {
            String header = names.get(i);
            if (!header.startsWith("tasks.")) {
                continue;
            }
            String taskName = stripQuotes(header.substring("tasks.".length())).trim();
            if (taskName.isEmpty() || taskName.contains(".")) {
                continue;
            }
            int bodyStart = spans.get(i)[1];
            int bodyEnd = (i + 1 < names.size()) ? spans.get(i + 1)[0] : toml.length();
            tasks.put(taskName, normalize(toml.substring(bodyStart, bodyEnd)));
        }

        // Form 2: entries directly under [tasks] — inline tables
        // (`<name> = { run = "..." }`), dotted keys (`<name>.run = "..."`)
        // and the string shorthand (`<name> = "docker compose up -d"`).
        String tasksBody = sectionBody(toml, "tasks");
        if (!tasksBody.isBlank()) {
            String joined = tasksBody.replaceAll("\\R\\s*", " ");
            Matcher entry = Pattern
                    .compile("([A-Za-z0-9_.\\-]+|\"[^\"]+\"|'[^']+')\\s*=\\s*(\\{[^}]*})")
                    .matcher(joined);
            while (entry.find()) {
                tasks.merge(stripQuotes(entry.group(1)), normalize(entry.group(2)),
                        (a, b) -> a + " " + b);
            }
            Matcher dotted = Pattern
                    .compile("([A-Za-z0-9_\\-]+|\"[^\"]+\"|'[^']+')\\.(run|cmd)\\s*=\\s*(\"[^\"]*\"|\\[[^\\]]*\\])")
                    .matcher(joined);
            while (dotted.find()) {
                tasks.merge(stripQuotes(dotted.group(1)), normalize(dotted.group(3)),
                        (a, b) -> a + " " + b);
            }
            Matcher shorthand = Pattern
                    .compile("(?:^|[}\\]])\\s*([A-Za-z0-9_\\-]+|\"[^\"]+\"|'[^']+')\\s*=\\s*\"([^\"]*)\"")
                    .matcher(joined);
            while (shorthand.find()) {
                tasks.merge(stripQuotes(shorthand.group(1)), normalize(shorthand.group(2)),
                        (a, b) -> a + " " + b);
            }
        }
        return tasks;
    }

    /** Finds a task (by any of the accepted names) whose body contains a command. */
    private static void assertTaskRuns(Map<String, String> tasks, Set<String> acceptedNames,
                                       String description, String... commandAlternatives) {
        for (Map.Entry<String, String> task : tasks.entrySet()) {
            if (!acceptedNames.contains(task.getKey())) {
                continue;
            }
            for (String command : commandAlternatives) {
                if (task.getValue().contains(command)) {
                    return;
                }
            }
        }
        assertTrue(false,
                "mise must provide a task " + acceptedNames + " that runs `" + description
                        + "` (one of " + String.join("` / `", commandAlternatives)
                        + "); tasks found: " + new TreeSet<>(tasks.keySet()));
    }

    private static String pomJavaVersion(String pom) {
        Matcher matcher = Pattern.compile("<java\\.version>\\s*([^<]+?)\\s*</java\\.version>")
                .matcher(pom);
        assertTrue(matcher.find(), "pom.xml must pin <java.version>");
        return matcher.group(1).trim();
    }

    private static Integer majorOf(String version) {
        Matcher matcher = Pattern.compile("^(\\d+)").matcher(version.trim());
        return matcher.find() ? Integer.parseInt(matcher.group(1)) : null;
    }

    private static boolean isAvailable(String binary) {
        try {
            Process probe = new ProcessBuilder(binary, "--version")
                    .redirectErrorStream(true)
                    .start();
            probe.getInputStream().readAllBytes();
            return probe.waitFor(10, TimeUnit.SECONDS) && probe.exitValue() == 0;
        } catch (IOException | InterruptedException e) {
            if (e instanceof InterruptedException) {
                Thread.currentThread().interrupt();
            }
            return false;
        }
    }

    // ------------------------------------------------------------------
    // File shape: exactly one root mise.toml, no duplicate version files
    // ------------------------------------------------------------------

    @Test
    void miseToml_existsAtRepositoryRoot() throws IOException {
        requireMiseToml();
    }

    @Test
    void noDuplicateVersionOrLocalOverrideFiles_areCommitted() {
        assertFalse(Files.exists(ROOT.resolve(".tool-versions")),
                "mise.toml must be the only version file; no .tool-versions (asdf-style) duplicate");
        assertFalse(Files.exists(ROOT.resolve("mise.local.toml")),
                "machine-local mise.local.toml must not be committed");
        assertFalse(Files.exists(ROOT.resolve(".mise.toml")),
                "the mise configuration must live in mise.toml at the root, not .mise.toml");
    }

    @Test
    void gitignore_stillExcludesRealEnvAndLocalMiseOverrideIfUsed() throws IOException {
        String gitignore = readProjectFile(".gitignore");
        assertTrue(gitignore.lines().anyMatch(line -> line.trim().equals(".env")),
                ".gitignore must keep excluding the real .env (only .env.example is committed)");
        // A committed mise.local.toml is forbidden (checked above); if the
        // builder documents/excludes it locally, that is fine, but a stale
        // entry alone must never be required.
    }

    // ------------------------------------------------------------------
    // [tools]: Java 21 + Node 22, nothing else (no PostgreSQL/Maven drift)
    // ------------------------------------------------------------------

    @Test
    void tools_pinsJavaMatchingPomAndNode22() throws IOException {
        String toml = requireMiseToml();
        assertTrue(hasSection(toml, "tools"), "mise.toml must define pinned tools under [tools]");

        Map<String, String> tools = parseTools(toml);
        String pomJava = pomJavaVersion(readProjectFile("pom.xml"));

        assertTrue(tools.containsKey("java"),
                "[tools] must pin java; tools found: " + tools.keySet());
        assertTrue(tools.containsKey("node"),
                "[tools] must pin node; tools found: " + tools.keySet());

        Integer javaMajor = majorOf(tools.get("java"));
        assertTrue(javaMajor != null && javaMajor == 21,
                "mise java must resolve to a 21.x LTS (README/pom.xml java.version=21), but was: "
                        + tools.get("java"));
        assertTrue(String.valueOf(javaMajor).equals(pomJava.trim()),
                "mise java major (" + tools.get("java") + ") must not drift from pom.xml "
                        + "java.version (" + pomJava + ")");

        Integer nodeMajor = majorOf(tools.get("node"));
        assertTrue(nodeMajor != null && nodeMajor == 22,
                "mise node must resolve to 22.x satisfying Angular 22 engines "
                        + "(^22.22.3 || ^24.15.0 || >=26.0.0) and the README (Node 22 LTS), but was: "
                        + tools.get("node"));
    }

    @Test
    void tools_containsOnlyJavaAndNode_noPostgresOrMavenUnderMise() throws IOException {
        String toml = requireMiseToml();
        Map<String, String> tools = parseTools(toml);

        assertFalse(tools.containsKey("postgres"),
                "PostgreSQL must stay in compose.yaml (postgres:17-alpine), not be managed by mise");
        assertFalse(tools.containsKey("postgresql"),
                "PostgreSQL must stay in compose.yaml (postgres:17-alpine), not be managed by mise");
        assertFalse(tools.containsKey("maven"),
                "Maven must stay the pinned wrapper (./mvnw), not be managed by mise");
        assertFalse(tools.containsKey("docker"),
                "Docker/Compose must not be replaced by a mise-managed tool");
        assertTrue(Set.of("java", "node").containsAll(tools.keySet()),
                "[tools] must pin only java and node (no additional version sources of truth); found: "
                        + tools.keySet());
    }

    @Test
    void noVersionDrift_pomComposeAndFrontendStayAuthoritative() throws IOException {
        String toml = requireMiseToml();
        Map<String, String> tools = parseTools(toml);

        // pom.xml still pins Java 21 and the mise pin must agree with it.
        String pomJava = pomJavaVersion(readProjectFile("pom.xml"));
        assertTrue(pomJava.equals("21"), "pom.xml java.version must remain 21, but was " + pomJava);
        Integer javaMajor = majorOf(tools.getOrDefault("java", ""));
        assertTrue(javaMajor != null && javaMajor.toString().equals(pomJava),
                "mise java (" + tools.get("java") + ") drifts from pom.xml java.version (" + pomJava + ")");

        // compose.yaml still owns PostgreSQL 17.
        String compose = readProjectFile("compose.yaml");
        assertTrue(compose.contains("postgres:17-alpine"),
                "compose.yaml must keep defining PostgreSQL via postgres:17-alpine");

        // frontend/package.json (Angular 22 line) still requires Node 22 LTS per README.
        String pkg = readProjectFile("frontend/package.json");
        assertTrue(pkg.contains("\"@angular/core\""),
                "frontend/package.json must still be the Angular frontend definition");
        String readme = readProjectFile("README.md");
        assertTrue(readme.contains("Node.js | 22") || readme.contains("Node.js 22") || readme.contains("Node 22"),
                "README must keep fixing Node.js 22 LTS as the authoritative version");
    }

    // ------------------------------------------------------------------
    // [tasks]: thin wrappers around the already documented commands
    // ------------------------------------------------------------------

    @Test
    void tasks_databaseStartAndStop_viaDockerCompose() throws IOException {
        Map<String, String> tasks = parseTasks(requireMiseToml());
        assertFalse(tasks.isEmpty(), "mise.toml must define [tasks] wrappers");
        assertTaskRuns(tasks, Set.of("db-up", "db-start", "database-up", "database-start"),
                "docker compose up -d", "docker compose up -d");
        assertTaskRuns(tasks, Set.of("db-down", "db-stop", "database-down", "database-stop"),
                "docker compose down", "docker compose down");
    }

    @Test
    void tasks_noDestructiveDatabaseTeardownByDefault() throws IOException {
        String flat = normalize(requireMiseToml());
        assertFalse(flat.contains("docker compose down -v"),
                "no mise task may destroy the database volume by default (no `docker compose down -v`)");
        assertFalse(flat.contains("docker compose down --volumes"),
                "no mise task may destroy the database volume by default (no `docker compose down --volumes`)");
    }

    @Test
    void tasks_backendStartAndTest_viaMavenWrapper() throws IOException {
        Map<String, String> tasks = parseTasks(requireMiseToml());
        assertTaskRuns(tasks, Set.of("backend", "backend-start", "start-backend", "server", "backend-dev"),
                "./mvnw spring-boot:run", "./mvnw spring-boot:run");
        assertTaskRuns(tasks, Set.of("test-backend", "backend-test"),
                "./mvnw test", "./mvnw test");
        // The wrapper, not a mise/system Maven, is the backend entry point.
        for (Map.Entry<String, String> task : tasks.entrySet()) {
            if (!Set.of("backend", "backend-start", "start-backend", "server", "backend-dev",
                    "test-backend", "backend-test").contains(task.getKey())) {
                continue;
            }
            assertFalse(Pattern.compile("(^|[\\s\"'])mvn\\s").matcher(" " + task.getValue()).find(),
                    "task '" + task.getKey() + "' must use ./mvnw, not a bare `mvn`: " + task.getValue());
        }
    }

    @Test
    void tasks_frontendStartTestAndBuild_viaNpmPrefix() throws IOException {
        Map<String, String> tasks = parseTasks(requireMiseToml());
        assertTaskRuns(tasks, Set.of("frontend", "frontend-start", "start-frontend", "frontend-dev"),
                "npm --prefix frontend start",
                "npm --prefix frontend start", "npm --prefix frontend run start");
        assertTaskRuns(tasks, Set.of("test-frontend", "frontend-test"),
                "npm --prefix frontend test", "npm --prefix frontend test");
        assertTaskRuns(tasks, Set.of("build-frontend", "frontend-build"),
                "npm --prefix frontend run build", "npm --prefix frontend run build");
    }

    @Test
    void tasks_frontendInstallIfPresent_usesLockfileCi() throws IOException {
        String flat = normalize(requireMiseToml());
        boolean hasInstallTask = parseTasks(requireMiseToml()).keySet().stream()
                .anyMatch(name -> name.contains("install"));
        boolean runsNpmInstall = flat.contains("npm --prefix frontend install")
                || flat.contains("npm install --prefix frontend");
        if (hasInstallTask || runsNpmInstall) {
            assertTrue(flat.contains("npm --prefix frontend ci"),
                    "a frontend dependency-install mise task must use the lockfile (`npm --prefix frontend ci`)");
            assertFalse(runsNpmInstall,
                    "a frontend dependency-install mise task must use `npm ci` (lockfile), not `npm install`");
        }
    }

    @Test
    void miseBinary_whenAvailable_parsesConfigAndListsDocumentedTasks() throws IOException, InterruptedException {
        String toml = requireMiseToml();
        Assumptions.assumeTrue(isAvailable("mise"),
                "mise binary not available in this environment; TOML/task checks above still apply");

        ProcessBuilder builder = new ProcessBuilder(
                "mise", "--yes", "tasks", "ls", "--name-only", "--local")
                .directory(ROOT.toFile())
                .redirectErrorStream(true);
        builder.environment().put("MISE_TRUSTED_CONFIG_PATHS", ROOT.toString());
        Process process = builder.start();
        String out = new String(process.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        boolean finished = process.waitFor(30, TimeUnit.SECONDS);
        assertTrue(finished, "mise tasks ls did not finish within 30s");
        assertTrue(process.exitValue() == 0,
                "mise.toml must parse: `mise tasks ls` failed with output:\n" + out + "\nConfig was:\n" + toml);

        Set<String> listed = new TreeSet<>(List.of(out.lines().map(String::trim)
                .filter(line -> !line.isEmpty()).toArray(String[]::new)));
        assertFalse(listed.isEmpty(), "mise tasks ls must list the documented tasks, output was: " + out);
        Set<String> documented = Set.of("db-up", "db-down", "backend", "frontend",
                "test-backend", "test-frontend", "build-frontend",
                "db-start", "db-stop", "backend-start", "frontend-start",
                "backend-test", "frontend-test", "frontend-build");
        Set<String> overlap = new TreeSet<>(listed);
        overlap.retainAll(documented);
        assertTrue(overlap.size() >= 4,
                "mise tasks ls must list the documented tasks (db-up/db-down/backend/frontend/"
                        + "test-backend/test-frontend/build-frontend or accepted aliases); listed: " + listed);
    }

    // ------------------------------------------------------------------
    // README: mise documented as preferred entry point, manual flow kept
    // ------------------------------------------------------------------

    @Test
    void readme_documentsMiseInstallAndRun_andKeepsManualCommands() throws IOException {
        String readme = readProjectFile("README.md");
        String lower = readme.toLowerCase();

        assertTrue(lower.contains("mise"),
                "README must document mise (Voraussetzungen/Start) as the preferred entry point");
        assertTrue(normalize(readme).contains("mise install"),
                "README must document `mise install` to provision the pinned tools");
        assertTrue(normalize(readme).contains("mise run"),
                "README must document `mise run <task>` for the wrapped commands");

        // Manual equivalents must remain valid.
        String flatReadme = normalize(readme);
        assertTrue(flatReadme.contains("docker compose up -d"),
                "README must keep the manual `docker compose up -d` command");
        assertTrue(flatReadme.contains("./mvnw spring-boot:run"),
                "README must keep the manual `./mvnw spring-boot:run` command");
        assertTrue(flatReadme.contains("npm --prefix frontend start"),
                "README must keep the manual `npm --prefix frontend start` command");
        assertTrue(flatReadme.contains("./mvnw test"),
                "README must keep the manual `./mvnw test` command");
    }
}
