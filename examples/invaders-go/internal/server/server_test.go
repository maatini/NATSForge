package server

import (
	"io"
	"net/http"
	"net/http/cookiejar"
	"net/http/httptest"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"testing"

	"spaceinvaders/internal/game"
)

// Helpers -------------------------------------------------------------------

func newTestServer(t *testing.T) (*Server, *httptest.Server) {
	t.Helper()
	srv, err := New()
	if err != nil {
		t.Fatalf("New() returned error: %v", err)
	}
	if srv == nil {
		t.Fatal("New() returned nil server")
	}
	ts := httptest.NewServer(srv.Handler())
	t.Cleanup(ts.Close)
	return srv, ts
}

func newJarClient(t *testing.T) *http.Client {
	t.Helper()
	jar, err := cookiejar.New(nil)
	if err != nil {
		t.Fatalf("cookiejar.New: %v", err)
	}
	return &http.Client{Jar: jar}
}

func doGet(t *testing.T, c *http.Client, u string) (*http.Response, string) {
	t.Helper()
	resp, err := c.Get(u)
	if err != nil {
		t.Fatalf("GET %s: %v", u, err)
	}
	defer resp.Body.Close()
	b, err := io.ReadAll(resp.Body)
	if err != nil {
		t.Fatalf("reading GET %s response: %v", u, err)
	}
	return resp, string(b)
}

func doPost(t *testing.T, c *http.Client, u string, form url.Values) (*http.Response, string) {
	t.Helper()
	var body io.Reader
	if form != nil {
		body = strings.NewReader(form.Encode())
	}
	req, err := http.NewRequest(http.MethodPost, u, body)
	if err != nil {
		t.Fatalf("building POST %s: %v", u, err)
	}
	if form != nil {
		req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	}
	resp, err := c.Do(req)
	if err != nil {
		t.Fatalf("POST %s: %v", u, err)
	}
	defer resp.Body.Close()
	b, err := io.ReadAll(resp.Body)
	if err != nil {
		t.Fatalf("reading POST %s response: %v", u, err)
	}
	return resp, string(b)
}

// attrString returns the value of the first matching HTML attribute.
func attrString(t *testing.T, body, name string) string {
	t.Helper()
	re := regexp.MustCompile(regexp.QuoteMeta(name) + `="([^"]*)"`)
	m := re.FindStringSubmatch(body)
	if m == nil {
		t.Fatalf("attribute %q not found in board HTML", name)
	}
	return m[1]
}

// attrInt returns the value of the first matching integer HTML attribute.
func attrInt(t *testing.T, body, name string) int {
	t.Helper()
	raw := attrString(t, body, name)
	n, err := strconv.Atoi(raw)
	if err != nil {
		t.Fatalf("attribute %q = %q is not an integer: %v", name, raw, err)
	}
	return n
}

var alienClassRe = regexp.MustCompile(`class="alien[ "]`)

// countAliens counts rendered alien elements (class="alien ...").
func countAliens(body string) int {
	return len(alienClassRe.FindAllString(body, -1))
}

func requireSessionCookie(t *testing.T, c *http.Client, base *url.URL) *http.Cookie {
	t.Helper()
	for _, ck := range c.Jar.Cookies(base) {
		if ck.Name == "si_session" {
			return ck
		}
	}
	t.Fatalf("cookie %q was not stored by the client", "si_session")
	return nil
}

// Tests ---------------------------------------------------------------------

func TestNewParsesTemplates(t *testing.T) {
	srv, err := New()
	if err != nil {
		t.Fatalf("New() returned error: %v", err)
	}
	if srv == nil {
		t.Fatal("New() returned nil server")
	}
	if srv.sessions == nil {
		t.Error("New() did not initialize the session store")
	}
}

func TestIndexRendersBoardAndSetsCookie(t *testing.T) {
	_, ts := newTestServer(t)
	client := newJarClient(t)

	resp, body := doGet(t, client, ts.URL+"/")
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("GET / status = %d, want 200", resp.StatusCode)
	}
	if ct := resp.Header.Get("Content-Type"); !strings.Contains(ct, "text/html") {
		t.Errorf("GET / Content-Type = %q, want text/html", ct)
	}

	for _, want := range []string{
		`id="board"`,
		`data-status="playing"`,
		`hx-post="/game/tick"`,
		`hx-trigger="every 100ms"`,
		`/static/htmx.min.js`,
	} {
		if !strings.Contains(body, want) {
			t.Errorf("index page is missing %q", want)
		}
	}

	if got, want := countAliens(body), game.AliensRows*game.AliensCols; got != want {
		t.Errorf("rendered aliens = %d, want %d", got, want)
	}
	if got := attrInt(t, body, "data-lives"); got != 3 {
		t.Errorf("data-lives = %d, want 3", got)
	}
	if got := attrInt(t, body, "data-score"); got != 0 {
		t.Errorf("data-score = %d, want 0", got)
	}
	if got, want := attrInt(t, body, "data-player-x"), (game.Width-game.PlayerW)/2; got != want {
		t.Errorf("data-player-x = %d, want %d", got, want)
	}

	var session *http.Cookie
	for _, ck := range resp.Cookies() {
		if ck.Name == "si_session" {
			session = ck
		}
	}
	if session == nil {
		t.Fatal("GET / did not set the si_session cookie")
	}
	if session.Value == "" {
		t.Error("si_session cookie is empty")
	}
	if len(session.Value) != 32 {
		t.Errorf("si_session length = %d, want 32 hex chars (16 random bytes)", len(session.Value))
	}
	if !session.HttpOnly {
		t.Error("si_session cookie must be HttpOnly")
	}
	if session.Path != "/" {
		t.Errorf("si_session Path = %q, want /", session.Path)
	}
	if session.SameSite != http.SameSiteLaxMode {
		t.Errorf("si_session SameSite = %v, want Lax", session.SameSite)
	}
}

func TestTickAdvancesBoard(t *testing.T) {
	_, ts := newTestServer(t)
	client := newJarClient(t)
	doGet(t, client, ts.URL+"/")

	_, body1 := doPost(t, client, ts.URL+"/game/tick", nil)
	if got := attrString(t, body1, "data-status"); got != "playing" {
		t.Fatalf("data-status after tick = %q, want playing", got)
	}
	if got, want := countAliens(body1), game.AliensRows*game.AliensCols; got != want {
		t.Errorf("aliens after tick = %d, want %d", got, want)
	}
	startX := attrInt(t, body1, "data-player-x")
	if startX != (game.Width-game.PlayerW)/2 {
		t.Errorf("player moved without input: data-player-x = %d, want %d", startX, (game.Width-game.PlayerW)/2)
	}

	// Ticks 2..7 must not change the rendered board (formation steps every 8 ticks).
	_, body7 := doPost(t, client, ts.URL+"/game/tick", nil) // tick 2
	for tick := 2; tick < game.AlienStepEvery-1; tick++ {   // ticks 3..7
		_, body7 = doPost(t, client, ts.URL+"/game/tick", nil)
	}
	if body7 != body1 {
		t.Error("board changed before the first formation step tick")
	}

	// Tick 8 moves the formation, so the rendered board must change.
	_, body8 := doPost(t, client, ts.URL+"/game/tick", nil)
	if body8 == body1 {
		t.Error("board did not change on the formation step tick")
	}
	if got := attrString(t, body8, "data-status"); got != "playing" {
		t.Errorf("data-status after formation step = %q, want playing", got)
	}
	if got, want := countAliens(body8), game.AliensRows*game.AliensCols; got != want {
		t.Errorf("aliens after formation step = %d, want %d", got, want)
	}
	if got := attrInt(t, body8, "data-player-x"); got != startX {
		t.Errorf("player moved without input: data-player-x = %d, want %d", got, startX)
	}
}

func TestInputMovesPlayer(t *testing.T) {
	_, ts := newTestServer(t)
	client := newJarClient(t)
	_, indexBody := doGet(t, client, ts.URL+"/")
	startX := attrInt(t, indexBody, "data-player-x")

	doPost(t, client, ts.URL+"/game/input", url.Values{"direction": {"right"}})
	_, rightBody := doPost(t, client, ts.URL+"/game/tick", nil)
	if got, want := attrInt(t, rightBody, "data-player-x"), startX+game.PlayerSpeed; got != want {
		t.Fatalf("player X after direction=right + tick = %d, want %d", got, want)
	}

	doPost(t, client, ts.URL+"/game/input", url.Values{"direction": {"left"}})
	_, leftBody := doPost(t, client, ts.URL+"/game/tick", nil)
	if got := attrInt(t, leftBody, "data-player-x"); got != startX {
		t.Fatalf("player X after direction=left + tick = %d, want %d", got, startX)
	}

	doPost(t, client, ts.URL+"/game/input", url.Values{"direction": {"stop"}})
	_, stopBody := doPost(t, client, ts.URL+"/game/tick", nil)
	if got := attrInt(t, stopBody, "data-player-x"); got != startX {
		t.Fatalf("player X after direction=stop + tick = %d, want %d (no movement)", got, startX)
	}
	_, stopBody2 := doPost(t, client, ts.URL+"/game/tick", nil)
	if got := attrInt(t, stopBody2, "data-player-x"); got != startX {
		t.Fatalf("player X after second stop tick = %d, want %d (no movement)", got, startX)
	}
}

func TestInvalidDirectionReturns400(t *testing.T) {
	_, ts := newTestServer(t)
	client := newJarClient(t)
	doGet(t, client, ts.URL+"/")

	resp, _ := doPost(t, client, ts.URL+"/game/input", url.Values{"direction": {"diagonal"}})
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("invalid direction status = %d, want 400", resp.StatusCode)
	}
}

func TestShootRendersBullet(t *testing.T) {
	_, ts := newTestServer(t)
	client := newJarClient(t)
	doGet(t, client, ts.URL+"/")

	_, body := doPost(t, client, ts.URL+"/game/shoot", nil)
	if got := strings.Count(body, "bullet-player"); got != 1 {
		t.Fatalf("bullet-player occurrences after shoot = %d, want 1", got)
	}

	// MaxPlayerBullets = 1: a second shot before the first one lands is a no-op.
	_, body2 := doPost(t, client, ts.URL+"/game/shoot", nil)
	if got := strings.Count(body2, "bullet-player"); got != 1 {
		t.Fatalf("bullet-player occurrences after second shoot = %d, want 1", got)
	}
}

func TestRestartResetsState(t *testing.T) {
	srv, ts := newTestServer(t)
	client := newJarClient(t)
	doGet(t, client, ts.URL+"/")

	base, err := url.Parse(ts.URL)
	if err != nil {
		t.Fatalf("parsing test server URL: %v", err)
	}
	sessionID := requireSessionCookie(t, client, base).Value
	sess := srv.sessions.get(sessionID)
	if sess == nil {
		t.Fatalf("session %q not found in store", sessionID)
	}

	sess.mu.Lock()
	sess.game.Score = 99
	sess.game.Lives = 0
	sess.game.Status = game.StatusGameOver
	sess.mu.Unlock()

	_, body := doPost(t, client, ts.URL+"/game/restart", nil)
	if got := attrInt(t, body, "data-score"); got != 0 {
		t.Errorf("data-score after restart = %d, want 0", got)
	}
	if got := attrInt(t, body, "data-lives"); got != 3 {
		t.Errorf("data-lives after restart = %d, want 3", got)
	}
	if got := attrString(t, body, "data-status"); got != "playing" {
		t.Errorf("data-status after restart = %q, want playing", got)
	}
	if !strings.Contains(body, `hx-trigger="every 100ms"`) {
		t.Error("polling trigger is missing after restart")
	}
	if got, want := countAliens(body), game.AliensRows*game.AliensCols; got != want {
		t.Errorf("aliens after restart = %d, want %d", got, want)
	}
}

func TestGameOverOverlayAndPollingStops(t *testing.T) {
	srv, ts := newTestServer(t)
	client := newJarClient(t)
	doGet(t, client, ts.URL+"/")

	base, err := url.Parse(ts.URL)
	if err != nil {
		t.Fatalf("parsing test server URL: %v", err)
	}
	sessionID := requireSessionCookie(t, client, base).Value
	sess := srv.sessions.get(sessionID)
	if sess == nil {
		t.Fatalf("session %q not found in store", sessionID)
	}

	sess.mu.Lock()
	sess.game.Status = game.StatusGameOver
	sess.mu.Unlock()

	_, body := doPost(t, client, ts.URL+"/game/tick", nil)
	if got := attrString(t, body, "data-status"); got != "game_over" {
		t.Errorf("data-status = %q, want game_over", got)
	}
	if !strings.Contains(body, `hx-post="/game/restart"`) {
		t.Error("game over board has no restart button")
	}
	if strings.Contains(body, `hx-trigger="every 100ms"`) {
		t.Error("polling trigger must be absent when the game is over")
	}
}

func TestSessionsAreIsolated(t *testing.T) {
	_, ts := newTestServer(t)
	clientA := newJarClient(t)
	clientB := newJarClient(t)

	doGet(t, clientA, ts.URL+"/")
	doGet(t, clientB, ts.URL+"/")

	base, err := url.Parse(ts.URL)
	if err != nil {
		t.Fatalf("parsing test server URL: %v", err)
	}
	cookieA := requireSessionCookie(t, clientA, base)
	cookieB := requireSessionCookie(t, clientB, base)
	if cookieA.Value == cookieB.Value {
		t.Fatalf("both clients share session %q", cookieA.Value)
	}

	doPost(t, clientA, ts.URL+"/game/input", url.Values{"direction": {"right"}})
	_, bodyA := doPost(t, clientA, ts.URL+"/game/tick", nil)
	_, bodyB := doPost(t, clientB, ts.URL+"/game/tick", nil)

	wantA := (game.Width-game.PlayerW)/2 + game.PlayerSpeed
	if got := attrInt(t, bodyA, "data-player-x"); got != wantA {
		t.Errorf("client A player X = %d, want %d", got, wantA)
	}
	wantB := (game.Width - game.PlayerW) / 2
	if got := attrInt(t, bodyB, "data-player-x"); got != wantB {
		t.Errorf("client B player X = %d, want %d (sessions must be isolated)", got, wantB)
	}
}

func TestStaticAssetsServed(t *testing.T) {
	_, ts := newTestServer(t)
	client := newJarClient(t)

	cases := []struct {
		path        string
		contentType string
	}{
		{"/static/style.css", "text/css"},
		{"/static/game.js", "javascript"},
		{"/static/htmx.min.js", "javascript"},
	}
	for _, tc := range cases {
		resp, body := doGet(t, client, ts.URL+tc.path)
		if resp.StatusCode != http.StatusOK {
			t.Errorf("GET %s status = %d, want 200", tc.path, resp.StatusCode)
			continue
		}
		if len(strings.TrimSpace(body)) == 0 {
			t.Errorf("GET %s returned an empty body", tc.path)
		}
		if ct := resp.Header.Get("Content-Type"); !strings.Contains(ct, tc.contentType) {
			t.Errorf("GET %s Content-Type = %q, want it to contain %q", tc.path, ct, tc.contentType)
		}
	}
}
