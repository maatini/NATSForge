package web_test

// These tests treat the web package as a black box and assume the public entry
// point:
//
//	func NewServer() http.Handler
//
// The rendered board fragment must expose the player as an element with the
// exact class token "player" whose style carries a horizontal position as
// "left:<number>%". The HUD must expose elements with ids "hud-score" and
// "hud-lives" whose text contains the numeric score and remaining lives.
// These selectors are the stable contract between the HTMX UI and the tests.

import (
	"io"
	"net/http"
	"net/http/cookiejar"
	"net/http/httptest"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"

	"example.com/invaders/internal/web"
)

type testClient struct {
	t    *testing.T
	base string
	c    *http.Client
}

func newClient(t *testing.T) *testClient {
	t.Helper()
	srv := httptest.NewServer(web.NewServer())
	t.Cleanup(srv.Close)

	jar, err := cookiejar.New(nil)
	if err != nil {
		t.Fatalf("create cookie jar: %v", err)
	}
	return &testClient{
		t:    t,
		base: srv.URL,
		c:    &http.Client{Jar: jar, Timeout: 5 * time.Second},
	}
}

func (tc *testClient) do(method, path string, wantStatus int) (string, http.Header) {
	tc.t.Helper()
	req, err := http.NewRequest(method, tc.base+path, nil)
	if err != nil {
		tc.t.Fatalf("%s %s: build request: %v", method, path, err)
	}
	resp, err := tc.c.Do(req)
	if err != nil {
		tc.t.Fatalf("%s %s: request failed: %v", method, path, err)
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(resp.Body)
	if err != nil {
		tc.t.Fatalf("%s %s: read body: %v", method, path, err)
	}
	if resp.StatusCode != wantStatus {
		tc.t.Fatalf("%s %s: status = %d, want %d\nbody:\n%s",
			method, path, resp.StatusCode, wantStatus, truncate(string(body), 1200))
	}
	return string(body), resp.Header
}

var (
	playerElementRe = regexp.MustCompile(`(?s)<[^>]*class="(?:[^"]*\s)?player(?:\s[^"]*)?"[^>]*>`)
	leftPercentRe   = regexp.MustCompile(`left:\s*(-?[0-9]+(?:\.[0-9]+)?)%`)
	firstIntRe      = regexp.MustCompile(`[0-9]+`)
)

func truncate(s string, n int) string {
	if len(s) <= n {
		return s
	}
	return s[:n] + "..."
}

// playerLeftPct extracts the player's horizontal position in percent from a
// rendered board fragment.
func playerLeftPct(t *testing.T, body string) float64 {
	t.Helper()
	tag := playerElementRe.FindString(body)
	if tag == "" {
		t.Fatalf("no element with class token %q found in fragment:\n%s", "player", truncate(body, 800))
	}
	m := leftPercentRe.FindStringSubmatch(tag)
	if m == nil {
		t.Fatalf("player element has no left:<percent>%% style: %q", tag)
	}
	v, err := strconv.ParseFloat(m[1], 64)
	if err != nil {
		t.Fatalf("parse player left position %q: %v", m[1], err)
	}
	return v
}

// hudNumber reads the first integer rendered after the element with the given id.
func hudNumber(t *testing.T, body, id string) int {
	t.Helper()
	idx := strings.Index(body, `id="`+id+`"`)
	if idx < 0 {
		t.Fatalf("no element with id=%q in fragment:\n%s", id, truncate(body, 800))
	}
	window := body[idx:]
	if len(window) > 400 {
		window = window[:400]
	}
	m := firstIntRe.FindString(window)
	if m == "" {
		t.Fatalf("no number found in element id=%q: %q", id, truncate(window, 200))
	}
	v, err := strconv.Atoi(m)
	if err != nil {
		t.Fatalf("parse number %q for id=%q: %v", m, id, err)
	}
	return v
}

func approx(a, b, tol float64) bool {
	d := a - b
	if d < 0 {
		d = -d
	}
	return d <= tol
}

func TestIndexPageServesPlayableShell(t *testing.T) {
	tc := newClient(t)
	body, hdr := tc.do(http.MethodGet, "/", http.StatusOK)

	if ct := hdr.Get("Content-Type"); !strings.Contains(ct, "text/html") {
		t.Errorf("Content-Type = %q, want text/html", ct)
	}

	needles := []string{
		"htmx",            // HTMX is loaded
		`id="board"`,      // board container
		`hx-get="/state"`, // polling endpoint wired up
		"hx-trigger",      // polling trigger present
		"ArrowLeft",       // key binding
		"ArrowRight",      // key binding
		"keydown",         // key handling
		"keyup",           // key release handling
		"/input/",         // input endpoints referenced
	}
	for _, want := range needles {
		if !strings.Contains(body, want) {
			t.Errorf("index page does not contain %q", want)
		}
	}
}

func TestIndexPageSetsSessionCookie(t *testing.T) {
	tc := newClient(t)
	_, hdr := tc.do(http.MethodGet, "/", http.StatusOK)

	cookies := strings.Join(hdr.Values("Set-Cookie"), "\n")
	if !strings.Contains(cookies, "invaders_sid") {
		t.Errorf("Set-Cookie missing session cookie \"invaders_sid\": %q", cookies)
	}
	if !strings.Contains(cookies, "HttpOnly") {
		t.Errorf("session cookie is not HttpOnly: %q", cookies)
	}
}

func TestStateReturnsBoardFragment(t *testing.T) {
	tc := newClient(t)
	tc.do(http.MethodGet, "/", http.StatusOK)

	frag, hdr := tc.do(http.MethodGet, "/state", http.StatusOK)

	if ct := hdr.Get("Content-Type"); !strings.Contains(ct, "text/html") {
		t.Errorf("Content-Type = %q, want text/html", ct)
	}
	lower := strings.ToLower(frag)
	if strings.Contains(lower, "<html") || strings.Contains(lower, "<!doctype") {
		t.Errorf("/state must return a fragment, not a full document:\n%s", truncate(frag, 400))
	}

	needles := []string{
		`id="board"`,
		`hx-get="/state"`,
		`hud-score`,
		`hud-lives`,
		`class="player"`,
		`class="alien"`,
	}
	for _, want := range needles {
		if !strings.Contains(frag, want) {
			t.Errorf("/state fragment does not contain %q", want)
		}
	}

	if got := hudNumber(t, frag, "hud-score"); got != 0 {
		t.Errorf("initial HUD score = %d, want 0", got)
	}
	if got := hudNumber(t, frag, "hud-lives"); got != 3 {
		t.Errorf("initial HUD lives = %d, want 3", got)
	}
}

func TestLeftStartMovesPlayerAndLeftStopHalts(t *testing.T) {
	tc := newClient(t)
	tc.do(http.MethodGet, "/", http.StatusOK)

	frag, _ := tc.do(http.MethodGet, "/state", http.StatusOK)
	start := playerLeftPct(t, frag)

	tc.do(http.MethodPost, "/input/left-start", http.StatusNoContent)

	var moved float64 = start
	for i := 0; i < 10; i++ {
		frag, _ = tc.do(http.MethodGet, "/state", http.StatusOK)
		moved = playerLeftPct(t, frag)
	}
	if !(moved < start-1.0) {
		t.Fatalf("player did not move left: start=%v%%, after left-start=%v%%", start, moved)
	}

	tc.do(http.MethodPost, "/input/left-stop", http.StatusNoContent)

	frag, _ = tc.do(http.MethodGet, "/state", http.StatusOK)
	x1 := playerLeftPct(t, frag)
	frag, _ = tc.do(http.MethodGet, "/state", http.StatusOK)
	x2 := playerLeftPct(t, frag)

	if !approx(x1, x2, 0.2) {
		t.Errorf("player kept moving after left-stop: x1=%v%%, x2=%v%%", x1, x2)
	}
}

func TestFireSpawnsPlayerBullet(t *testing.T) {
	tc := newClient(t)
	tc.do(http.MethodGet, "/", http.StatusOK)
	tc.do(http.MethodGet, "/state", http.StatusOK)

	tc.do(http.MethodPost, "/input/fire", http.StatusNoContent)
	frag, _ := tc.do(http.MethodGet, "/state", http.StatusOK)

	if !strings.Contains(frag, `class="player-bullet"`) {
		t.Errorf("after firing, fragment has no player bullet:\n%s", truncate(frag, 800))
	}
}

func TestRestartResetsPositionAndHud(t *testing.T) {
	tc := newClient(t)
	tc.do(http.MethodGet, "/", http.StatusOK)

	frag, _ := tc.do(http.MethodGet, "/state", http.StatusOK)
	initial := playerLeftPct(t, frag)
	if got := hudNumber(t, frag, "hud-lives"); got != 3 {
		t.Fatalf("initial lives = %d, want 3", got)
	}

	tc.do(http.MethodPost, "/input/left-start", http.StatusNoContent)
	for i := 0; i < 10; i++ {
		frag, _ = tc.do(http.MethodGet, "/state", http.StatusOK)
	}
	if moved := playerLeftPct(t, frag); !(moved < initial-1.0) {
		t.Fatalf("setup failed: player did not move left (initial=%v%%, moved=%v%%)", initial, moved)
	}
	tc.do(http.MethodPost, "/input/left-stop", http.StatusNoContent)

	tc.do(http.MethodPost, "/restart", http.StatusNoContent)
	frag, _ = tc.do(http.MethodGet, "/state", http.StatusOK)

	if got := playerLeftPct(t, frag); !approx(got, initial, 0.5) {
		t.Errorf("player position after restart = %v%%, want initial %v%%", got, initial)
	}
	if got := hudNumber(t, frag, "hud-score"); got != 0 {
		t.Errorf("HUD score after restart = %d, want 0", got)
	}
	if got := hudNumber(t, frag, "hud-lives"); got != 3 {
		t.Errorf("HUD lives after restart = %d, want 3", got)
	}
}

func TestUnknownInputActionIsRejected(t *testing.T) {
	tc := newClient(t)
	tc.do(http.MethodGet, "/", http.StatusOK)
	tc.do(http.MethodPost, "/input/teleport", http.StatusBadRequest)
}

func TestSessionsAreIsolated(t *testing.T) {
	a := newClient(t)
	b := newClient(t)

	a.do(http.MethodGet, "/", http.StatusOK)
	b.do(http.MethodGet, "/", http.StatusOK)

	bFrag, _ := b.do(http.MethodGet, "/state", http.StatusOK)
	bStart := playerLeftPct(t, bFrag)

	a.do(http.MethodPost, "/input/left-start", http.StatusNoContent)
	for i := 0; i < 10; i++ {
		a.do(http.MethodGet, "/state", http.StatusOK)
	}

	bFrag, _ = b.do(http.MethodGet, "/state", http.StatusOK)
	bNow := playerLeftPct(t, bFrag)
	if !approx(bNow, bStart, 0.2) {
		t.Errorf("session B moved because session A pressed left: before=%v%%, after=%v%%", bStart, bNow)
	}

	aFrag, _ := a.do(http.MethodGet, "/state", http.StatusOK)
	aPos := playerLeftPct(t, aFrag)
	if !(aPos < bNow-1.0) {
		t.Errorf("session A did not move independently: A=%v%%, B=%v%%", aPos, bNow)
	}
}

func TestStaticStylesheetIsServed(t *testing.T) {
	tc := newClient(t)
	body, hdr := tc.do(http.MethodGet, "/static/style.css", http.StatusOK)

	if ct := hdr.Get("Content-Type"); !strings.Contains(ct, "text/css") {
		t.Errorf("Content-Type = %q, want text/css", ct)
	}
	if strings.TrimSpace(body) == "" {
		t.Errorf("/static/style.css returned an empty body")
	}
}
