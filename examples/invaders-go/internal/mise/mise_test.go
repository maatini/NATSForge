package mise_test

import (
	"context"
	"fmt"
	"io"
	"io/fs"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"
)

// Contract (ticket + plan): the repository gains a single root-level
// mise.toml that pins Go to the version in go.mod (1.23) under [tools] and
// defines exactly two tasks: "test" running `go test ./...` and "run"
// running `go run ./cmd/server`. No [env] values are set, no other tools or
// tasks are added, and no existing file changes. These tests are RED until
// that file exists with exactly that shape, and they stay green only when
// the real mise binary agrees (task discovery, toolchain resolution and
// both tasks actually working).

const innerGuardEnv = "SPACEINVADERS_MISE_INNER_TEST"

// repoRoot locates the repository root (two levels above internal/mise/,
// or the nearest ancestor containing go.mod and cmd/server/main.go).
func repoRoot(t *testing.T) string {
	t.Helper()
	_, file, _, ok := runtime.Caller(0)
	if !ok {
		t.Fatal("mise test: cannot locate test file path")
	}
	dir := filepath.Dir(file)
	for i := 0; i < 8; i++ {
		if _, err := os.Stat(filepath.Join(dir, "go.mod")); err == nil {
			if _, err := os.Stat(filepath.Join(dir, "cmd", "server", "main.go")); err == nil {
				return dir
			}
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			break
		}
		dir = parent
	}
	t.Fatalf("mise test: repository root not found above %s", file)
	return ""
}

func miseTomlPath(t *testing.T) string {
	t.Helper()
	return filepath.Join(repoRoot(t), "mise.toml")
}

// --- minimal TOML reader (stdlib only; understands the shapes mise.toml
// tasks/tools take: sections, dotted keys, string and array values, and
// inline tables for tasks) ---

type tomlDoc struct {
	sections map[string]map[string]string // section -> key -> raw value
	keys     []string                     // "section.key" in file order
}

func parseTOML(t *testing.T, content string) *tomlDoc {
	t.Helper()
	doc := &tomlDoc{sections: map[string]map[string]string{}}
	section := ""
	lines := strings.Split(content, "\n")
	for i := 0; i < len(lines); i++ {
		line := strings.TrimSpace(stripComment(lines[i]))
		if line == "" {
			continue
		}
		if strings.HasPrefix(line, "[") && strings.HasSuffix(line, "]") && !strings.HasPrefix(line, "[[") {
			section = strings.TrimSpace(line[1 : len(line)-1])
			if _, ok := doc.sections[section]; !ok {
				doc.sections[section] = map[string]string{}
			}
			continue
		}
		eq := strings.Index(line, "=")
		if eq < 0 {
			t.Fatalf("mise.toml: line %d is not a section or key=value: %q", i+1, lines[i])
		}
		key := strings.TrimSpace(line[:eq])
		key = strings.Trim(key, `"'`)
		val := strings.TrimSpace(line[eq+1:])
		// Multi-line arrays: keep consuming until brackets balance.
		for strings.HasPrefix(val, "[") && !strings.HasSuffix(val, "]") && i+1 < len(lines) {
			i++
			val += " " + strings.TrimSpace(stripComment(lines[i]))
		}
		if _, ok := doc.sections[section]; !ok {
			doc.sections[section] = map[string]string{}
		}
		doc.sections[section][key] = val
		doc.keys = append(doc.keys, section+"."+key)
	}
	return doc
}

func stripComment(s string) string {
	inStr := false
	for i := 0; i < len(s); i++ {
		switch s[i] {
		case '"':
			if i == 0 || s[i-1] != '\\' {
				inStr = !inStr
			}
		case '#':
			if !inStr {
				return s[:i]
			}
		}
	}
	return s
}

// stringValues extracts every quoted string from a raw TOML value, so both
// `run = "go test ./..."` and `run = ["go", "test", "./..."]` normalize to
// the same command.
func stringValues(raw string) []string {
	var out []string
	for i := 0; i < len(raw); i++ {
		if raw[i] != '"' && raw[i] != '\'' {
			continue
		}
		q := raw[i]
		for j := i + 1; j < len(raw); j++ {
			if raw[j] == q && raw[j-1] != '\\' {
				s := raw[i+1 : j]
				if q == '"' {
					if unq, err := strconv.Unquote(`"` + s + `"`); err == nil {
						s = unq
					}
				}
				out = append(out, s)
				i = j
				break
			}
		}
	}
	return out
}

func normalizeCommand(raw string) string {
	return strings.Join(strings.Fields(strings.Join(stringValues(raw), " ")), " ")
}

// toolVersion returns the pinned version for a tool from [tools], also
// accepting `go = { version = "1.23" }` and root-level `go = "1.23"`.
func (d *tomlDoc) toolVersion(name string) (string, bool) {
	for _, sec := range []string{"tools", ""} {
		if vals, ok := d.sections[sec]; ok {
			if raw, ok := vals[name]; ok {
				if vs := stringValues(raw); len(vs) > 0 {
					return vs[0], true
				}
			}
		}
	}
	return "", false
}

func (d *tomlDoc) toolNames() []string {
	names := map[string]bool{}
	for _, sec := range []string{"tools", ""} {
		for k := range d.sections[sec] {
			names[strings.Split(k, ".")[0]] = true
		}
	}
	out := make([]string, 0, len(names))
	for n := range names {
		out = append(out, n)
	}
	sort.Strings(out)
	return out
}

// taskCommand returns the normalized run command for a task, accepting
// [tasks.<name>] run = ..., [tasks] <name>.run = ..., [tasks]
// <name> = { run = ... }, and [tasks] <name> = "...".
func (d *tomlDoc) taskCommand(name string) (string, bool) {
	if vals, ok := d.sections["tasks."+name]; ok {
		if raw, ok := vals["run"]; ok {
			return normalizeCommand(raw), true
		}
	}
	if vals, ok := d.sections["tasks"]; ok {
		if raw, ok := vals[name+".run"]; ok {
			return normalizeCommand(raw), true
		}
		if raw, ok := vals[name]; ok {
			if i := strings.Index(raw, "run"); i >= 0 {
				if eq := strings.Index(raw[i:], "="); eq >= 0 {
					return normalizeCommand(raw[i+eq+1:]), true
				}
			}
			return normalizeCommand(raw), true
		}
	}
	return "", false
}

func (d *tomlDoc) taskNames() []string {
	names := map[string]bool{}
	for sec := range d.sections {
		if strings.HasPrefix(sec, "tasks.") {
			names[strings.TrimPrefix(sec, "tasks.")] = true
		}
	}
	if vals, ok := d.sections["tasks"]; ok {
		for k := range vals {
			names[strings.Split(k, ".")[0]] = true
		}
	}
	out := make([]string, 0, len(names))
	for n := range names {
		out = append(out, n)
	}
	sort.Strings(out)
	return out
}

func (d *tomlDoc) hasEnv() bool {
	for sec := range d.sections {
		if sec == "env" || strings.HasPrefix(sec, "env.") || sec == "env._" {
			return true
		}
	}
	if _, ok := d.sections["env"]; ok {
		return true
	}
	if vals, ok := d.sections[""]; ok {
		for k := range vals {
			if strings.HasPrefix(k, "env.") || k == "env" {
				return true
			}
		}
	}
	return false
}

func loadMiseTOML(t *testing.T) *tomlDoc {
	t.Helper()
	path := miseTomlPath(t)
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("mise.toml must exist at the repository root (%s): %v", path, err)
	}
	return parseTOML(t, string(data))
}

func goModVersion(t *testing.T) string {
	t.Helper()
	data, err := os.ReadFile(filepath.Join(repoRoot(t), "go.mod"))
	if err != nil {
		t.Fatalf("reading go.mod: %v", err)
	}
	m := regexp.MustCompile(`(?m)^go\s+(\d+\.\d+(?:\.\d+)?)\s*$`).FindSubmatch(data)
	if m == nil {
		t.Fatalf("go.mod has no `go <version>` line:\n%s", data)
	}
	return string(m[1])
}

// --- file contract ---

func TestMiseTomlExistsAtRepoRoot(t *testing.T) {
	path := miseTomlPath(t)
	info, err := os.Stat(path)
	if err != nil {
		t.Fatalf("mise.toml must exist at the repository root (%s): %v", path, err)
	}
	if info.IsDir() || info.Size() == 0 {
		t.Fatalf("mise.toml at %s must be a non-empty file", path)
	}
	// The plan puts tasks in mise.toml; a lone .tool-versions cannot hold
	// tasks and does not satisfy the ticket.
	if _, err := os.Stat(filepath.Join(repoRoot(t), ".tool-versions")); err == nil {
		t.Fatalf(".tool-versions must not replace mise.toml (it cannot hold the test/run tasks)")
	}
}

func TestMiseTomlPinsGoMatchingGoMod(t *testing.T) {
	doc := loadMiseTOML(t)
	want := goModVersion(t) // currently "1.23"

	if names := doc.toolNames(); len(names) != 1 || names[0] != "go" {
		t.Fatalf("mise.toml [tools] must pin exactly one tool (go), got %v in %q", names, doc.keys)
	}
	got, ok := doc.toolVersion("go")
	if !ok {
		t.Fatalf("mise.toml [tools] must pin go (e.g. go = %q matching go.mod), keys found: %q", want, doc.keys)
	}
	if got != want && !strings.HasPrefix(got, want+".") {
		t.Fatalf("mise.toml pins go = %q, but go.mod requires go %s; the pin must match go.mod", got, want)
	}
}

func TestMiseTomlTasksTestAndRun(t *testing.T) {
	doc := loadMiseTOML(t)

	if names := doc.taskNames(); len(names) != 2 || names[0] != "run" || names[1] != "test" {
		t.Fatalf("mise.toml must define exactly the tasks [run test], got %v", names)
	}

	testCmd, ok := doc.taskCommand("test")
	if !ok {
		t.Fatalf("mise.toml must define a [tasks.test] task")
	}
	if want := "go test ./..."; testCmd != want {
		t.Fatalf("mise.toml task test must run %q (the factory gate), got %q", want, testCmd)
	}

	runCmd, ok := doc.taskCommand("run")
	if !ok {
		t.Fatalf("mise.toml must define a [tasks.run] task")
	}
	if want := "go run ./cmd/server"; runCmd != want {
		t.Fatalf("mise.toml task run must run %q (the server target in cmd/server), got %q", want, runCmd)
	}
}

func TestMiseTomlHasNoEnvSection(t *testing.T) {
	doc := loadMiseTOML(t)
	if doc.hasEnv() {
		t.Fatalf("mise.toml must set no [env] values (server PORT/-addr defaults in cmd/server/main.go apply), found env keys in %q", doc.keys)
	}
}

// --- mise binary integration (skipped only when mise is not installed) ---

func requireMiseBinary(t *testing.T) string {
	t.Helper()
	// The file itself is the contract: fail loudly if it is missing even
	// when the binary checks below would be skipped.
	_ = loadMiseTOML(t)
	bin, err := exec.LookPath("mise")
	if err != nil {
		t.Skipf("mise binary not available (%v); file-contract tests above still apply", err)
	}
	return bin
}

// isolatedDir copies mise.toml into a fresh temp dir so mise does not merge
// ancestor/global configs (parent checkouts may define their own tasks).
func isolatedMiseDir(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	data, err := os.ReadFile(miseTomlPath(t))
	if err != nil {
		t.Fatalf("mise.toml must exist at the repository root: %v", err)
	}
	if err := os.WriteFile(filepath.Join(dir, "mise.toml"), data, 0o644); err != nil {
		t.Fatalf("writing isolated mise.toml copy: %v", err)
	}
	return dir
}

func miseEnv(dir string) []string {
	return append(os.Environ(),
		"MISE_YES=1",
		"MISE_TRUSTED_CONFIG_ROOTS="+dir,
	)
}

func runMise(t *testing.T, bin, dir string, timeout time.Duration, args ...string) (string, error) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, bin, args...)
	cmd.Dir = dir
	cmd.Env = miseEnv(dir)
	out, err := cmd.CombinedOutput()
	return string(out), err
}

func TestMiseTasksLsListsTestAndRun(t *testing.T) {
	bin := requireMiseBinary(t)
	dir := isolatedMiseDir(t)

	out, err := runMise(t, bin, dir, time.Minute, "tasks", "ls", "--local", "--name-only")
	if err != nil {
		t.Fatalf("`mise tasks ls` must parse the project mise.toml and list its tasks: %v\n%s", err, out)
	}
	names := map[string]bool{}
	for _, line := range strings.Fields(out) {
		names[line] = true
	}
	for _, want := range []string{"test", "run"} {
		if !names[want] {
			t.Fatalf("`mise tasks ls` must list task %q from mise.toml, got output:\n%s", want, out)
		}
	}
}

func TestMiseCurrentAndExecResolvePinnedGo(t *testing.T) {
	bin := requireMiseBinary(t)
	dir := isolatedMiseDir(t)
	want := goModVersion(t)

	out, err := runMise(t, bin, dir, time.Minute, "current", "go")
	if err != nil {
		t.Fatalf("`mise current go` must resolve the go pin from mise.toml: %v\n%s", err, out)
	}
	resolved := strings.TrimSpace(out)
	// `mise current` prints the configured (or resolved installed) version;
	// accept "1.23", "1.23.0", "1.23.12", ...
	if resolved != want && !strings.HasPrefix(resolved, want+".") && !strings.HasPrefix(resolved, want+" ") {
		t.Fatalf("`mise current go` = %q, want a %s.x toolchain matching go.mod (%s)", resolved, want, want)
	}

	out, err = runMise(t, bin, dir, 5*time.Minute, "exec", "--", "go", "version")
	if err != nil {
		t.Fatalf("`mise exec -- go version` must run the pinned toolchain (after `mise install`): %v\n%s", err, out)
	}
	if !regexp.MustCompile(`go version go1\.23\.`).MatchString(out) {
		t.Fatalf("`mise exec -- go version` must report a 1.23.x toolchain, got:\n%s", out)
	}
}

// copyRepo copies the working tree (without .git) into a temp dir so the
// `mise run test` / `mise run run` tasks execute against an isolated
// checkout whose only mise config is this repo's mise.toml.
func copyRepo(t *testing.T) string {
	t.Helper()
	src := repoRoot(t)
	dst := t.TempDir()
	err := filepath.WalkDir(src, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		rel, relErr := filepath.Rel(src, path)
		if relErr != nil {
			return relErr
		}
		if rel == ".git" || strings.HasPrefix(rel, ".git"+string(filepath.Separator)) {
			if d.IsDir() {
				return filepath.SkipDir
			}
			return nil
		}
		target := filepath.Join(dst, rel)
		if d.IsDir() {
			return os.MkdirAll(target, 0o755)
		}
		info, infoErr := d.Info()
		if infoErr != nil {
			return infoErr
		}
		data, readErr := os.ReadFile(path)
		if readErr != nil {
			return readErr
		}
		return os.WriteFile(target, data, info.Mode().Perm())
	})
	if err != nil {
		t.Fatalf("copying repo for isolated mise run: %v", err)
	}
	return dst
}

func runMiseIn(t *testing.T, bin, dir string, timeout time.Duration, env []string, args ...string) (string, error) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, bin, args...)
	cmd.Dir = dir
	cmd.Env = append(miseEnv(dir), env...)
	out, err := cmd.CombinedOutput()
	return string(out), err
}

func TestMiseRunTestPasses(t *testing.T) {
	bin := requireMiseBinary(t)
	if os.Getenv(innerGuardEnv) == "1" {
		t.Skip("inner `mise run test` invocation: recursion guard")
	}
	dir := copyRepo(t)

	out, err := runMiseIn(t, bin, dir, 5*time.Minute,
		[]string{innerGuardEnv + "=1"}, "run", "test")
	if err != nil {
		t.Fatalf("`mise run test` must pass identically to `go test ./...`: %v\n%s", err, out)
	}
	if !strings.Contains(out, "ok") && !strings.Contains(out, "no test files") {
		t.Fatalf("`mise run test` output does not look like a go test run:\n%s", out)
	}
}

func TestMiseRunRunServes(t *testing.T) {
	bin := requireMiseBinary(t)
	dir := copyRepo(t)

	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("allocating free port: %v", err)
	}
	port := ln.Addr().(*net.TCPAddr).Port
	_ = ln.Close()

	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	cmd := exec.CommandContext(ctx, bin, "run", "run")
	cmd.Dir = dir
	cmd.Env = append(miseEnv(dir),
		innerGuardEnv+"=1",
		fmt.Sprintf("PORT=%d", port),
	)
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	logPath := filepath.Join(dir, "mise-run.log")
	logFile, err := os.Create(logPath)
	if err != nil {
		t.Fatalf("creating server log: %v", err)
	}
	defer logFile.Close()
	cmd.Stdout = logFile
	cmd.Stderr = logFile
	if err := cmd.Start(); err != nil {
		t.Fatalf("starting `mise run run`: %v", err)
	}
	defer func() {
		if cmd.Process != nil {
			_ = syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL)
		}
		_ = cmd.Wait()
	}()

	url := fmt.Sprintf("http://127.0.0.1:%d/", port)
	client := &http.Client{Timeout: 2 * time.Second}
	deadline := time.Now().Add(90 * time.Second)
	var lastErr error
	for time.Now().Before(deadline) {
		resp, getErr := client.Get(url)
		if getErr == nil {
			_, _ = io.Copy(io.Discard, resp.Body)
			_ = resp.Body.Close()
			if resp.StatusCode == http.StatusOK {
				return
			}
			lastErr = fmt.Errorf("GET %s -> %s", url, resp.Status)
		} else {
			lastErr = getErr
		}
		time.Sleep(250 * time.Millisecond)
	}
	logData, _ := os.ReadFile(logPath)
	t.Fatalf("`mise run run` (PORT=%d) must serve HTTP 200 at %s within 90s: %v\nserver log:\n%s", port, url, lastErr, logData)
}
