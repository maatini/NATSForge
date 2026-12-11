package server_test

// Server contract exercised here (V2)
// ===================================
//
//   - GET / serves the playable shell. The board is a <canvas id="board">
//     element, the HUD and the game-over overlay keep their ids (#hud,
//     #overlay), a restart control exists and the page loads the embedded
//     /static/render.js, /static/input.js and /static/audio.js modules. The
//     shell must not depend on an external CDN or on HTMX any more.
//   - GET /static/{game.css,input.js,audio.js,render.js} serves the embedded
//     assets referenced by the shell.
//   - GET /ws upgrades to a WebSocket and streams JSON snapshots as data, not
//     pre-rendered HTML. Every snapshot carries seq, tickMs, width, height,
//     score, lives, wave, gameOver, player, aliens, playerBullets,
//     alienBombs, ufo, bunkers, powerUps, rapidFireMs and formationPhase.
//     seq increases monotonically and the initial game starts at score 0,
//     3 lives and wave 1.
//   - Input still flows to the engine over the socket: an ArrowLeft keydown
//     moves the ship. {"action":"restart"} resets the ship position, the
//     score and the lives, and the next snapshot reports the fresh state.

import (
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"

	"spaceinvaders/internal/server"
)

func newTestServer(t *testing.T) *httptest.Server {
	t.Helper()
	logger := slog.New(slog.NewTextHandler(io.Discard, nil))
	ts := httptest.NewServer(server.New(logger))
	t.Cleanup(ts.Close)
	return ts
}

func getBody(t *testing.T, url string) (int, http.Header, string) {
	t.Helper()
	resp, err := http.Get(url)
	if err != nil {
		t.Fatalf("GET %s: %v", url, err)
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(resp.Body)
	if err != nil {
		t.Fatalf("reading %s: %v", url, err)
	}
	return resp.StatusCode, resp.Header, string(body)
}

// tagWithID returns the first HTML tag in the document that declares the given
// id (double or single quoted).
func tagWithID(fragment, id string) string {
	for _, tag := range regexp.MustCompile(`<[^>]*>`).FindAllString(fragment, -1) {
		if strings.Contains(tag, `id="`+id+`"`) || strings.Contains(tag, `id='`+id+`'`) {
			return tag
		}
	}
	return ""
}

func TestIndexServesThePlayableShell(t *testing.T) {
	ts := newTestServer(t)
	status, _, body := getBody(t, ts.URL+"/")
	if status != http.StatusOK {
		t.Fatalf("GET / status = %d, want 200", status)
	}

	canvas := tagWithID(body, "board")
	if canvas == "" {
		t.Fatal("index page has no element with id=\"board\"")
	}
	if !strings.HasPrefix(strings.ToLower(canvas), "<canvas") {
		t.Fatalf("board must be a <canvas> element, got: %s", canvas)
	}

	for _, id := range []string{"hud", "overlay"} {
		if tagWithID(body, id) == "" {
			t.Errorf("index page has no element with id=%q", id)
		}
	}

	if !regexp.MustCompile(`(?i)restart`).MatchString(body) {
		t.Error("index page has no restart control")
	}

	for _, asset := range []string{
		"/static/render.js",
		"/static/input.js",
		"/static/audio.js",
		"game.css",
	} {
		if !strings.Contains(body, asset) {
			t.Errorf("index page does not reference %q", asset)
		}
	}

	lower := strings.ToLower(body)
	for _, banned := range []string{"cdn.jsdelivr", "unpkg.com", "htmx.org", "ws-connect", "hx-ext", "ws-send"} {
		if strings.Contains(lower, banned) {
			t.Errorf("index page still references %q; the game must run without external/HTMX assets", banned)
		}
	}
}

func TestStaticAssetsAreServed(t *testing.T) {
	ts := newTestServer(t)
	cases := []struct {
		name   string
		wantCT string
	}{
		{"game.css", "text/css"},
		{"input.js", "javascript"},
		{"audio.js", "javascript"},
		{"render.js", "javascript"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			status, header, body := getBody(t, ts.URL+"/static/"+tc.name)
			if status != http.StatusOK {
				t.Fatalf("GET /static/%s status = %d, want 200", tc.name, status)
			}
			if ct := header.Get("Content-Type"); !strings.Contains(ct, tc.wantCT) {
				t.Fatalf("Content-Type = %q, want it to contain %q", ct, tc.wantCT)
			}
			if strings.TrimSpace(body) == "" {
				t.Fatalf("%s is empty", tc.name)
			}
		})
	}
}

func TestWebSocketStreamsJSONSnapshotsAndHandlesRestart(t *testing.T) {
	ts := newTestServer(t)

	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()

	wsURL := "ws" + strings.TrimPrefix(ts.URL, "http") + "/ws"
	conn, _, err := websocket.Dial(ctx, wsURL, nil)
	if err != nil {
		t.Fatalf("dial %s: %v", wsURL, err)
	}
	defer conn.Close(websocket.StatusNormalClosure, "")

	lastSeq := -1
	readSnapshot := func() map[string]json.RawMessage {
		t.Helper()
		_, data, err := conn.Read(ctx)
		if err != nil {
			t.Fatalf("reading snapshot: %v", err)
		}
		var snap map[string]json.RawMessage
		if err := json.Unmarshal(data, &snap); err != nil {
			t.Fatalf("server message is not a JSON snapshot: %v (payload: %.200s)", err, data)
		}
		seq := int(jsonNumber(t, snap, "seq"))
		if seq <= lastSeq {
			t.Fatalf("snapshot seq = %d, want strictly greater than previous %d", seq, lastSeq)
		}
		lastSeq = seq
		return snap
	}

	first := readSnapshot()

	required := []string{
		"seq", "tickMs", "width", "height",
		"score", "lives", "wave", "gameOver",
		"player", "aliens", "playerBullets", "alienBombs",
		"ufo", "bunkers", "powerUps", "rapidFireMs", "formationPhase",
	}
	for _, key := range required {
		if _, ok := first[key]; !ok {
			t.Errorf("initial snapshot is missing key %q", key)
		}
	}

	if got := jsonNumber(t, first, "tickMs"); got != 50 {
		t.Errorf("tickMs = %v, want 50 (the 20 Hz default tick)", got)
	}
	if got := jsonNumber(t, first, "width"); got != 64 {
		t.Errorf("width = %v, want the default playfield width 64", got)
	}
	if got := jsonNumber(t, first, "height"); got != 40 {
		t.Errorf("height = %v, want the default playfield height 40", got)
	}
	if got := jsonNumber(t, first, "score"); got != 0 {
		t.Errorf("initial score = %v, want 0", got)
	}
	if got := jsonNumber(t, first, "lives"); got != 3 {
		t.Errorf("initial lives = %v, want 3", got)
	}
	if got := jsonNumber(t, first, "wave"); got != 1 {
		t.Errorf("initial wave = %v, want 1", got)
	}
	if got := jsonBool(t, first, "gameOver"); got {
		t.Errorf("initial gameOver = %v, want false", got)
	}
	if got := jsonNumber(t, first, "rapidFireMs"); got != 0 {
		t.Errorf("initial rapidFireMs = %v, want 0", got)
	}
	if got := jsonNumber(t, first, "formationPhase"); got != 0 {
		t.Errorf("initial formationPhase = %v, want 0", got)
	}

	var player struct {
		X float64 `json:"x"`
		Y float64 `json:"y"`
	}
	if err := json.Unmarshal(first["player"], &player); err != nil {
		t.Fatalf("player is not a {x,y} object: %v", err)
	}
	if player.X != 32 || player.Y != 37 {
		t.Errorf("initial player = {x:%v y:%v}, want {x:32 y:37}", player.X, player.Y)
	}

	aliens := jsonArray(t, first, "aliens")
	if got, want := len(aliens), 5*11; got != want {
		t.Errorf("initial snapshot has %d aliens, want the default formation of %d", got, want)
	}
	for i, raw := range aliens {
		var alien map[string]json.RawMessage
		if err := json.Unmarshal(raw, &alien); err != nil {
			t.Fatalf("alien %d is not an object: %v", i, err)
		}
		for _, key := range []string{"row", "col", "x", "y"} {
			if _, ok := alien[key]; !ok {
				t.Errorf("alien %d is missing key %q", i, key)
			}
		}
	}

	if got := len(jsonArray(t, first, "playerBullets")); got != 0 {
		t.Errorf("initial playerBullets has %d entries, want 0", got)
	}
	if got := len(jsonArray(t, first, "alienBombs")); got != 0 {
		t.Errorf("initial alienBombs has %d entries, want 0", got)
	}
	if got := len(jsonArray(t, first, "bunkers")); got == 0 {
		t.Error("initial snapshot has no bunkers, want the configured destructible bunkers")
	}
	if got := len(jsonArray(t, first, "powerUps")); got != 0 {
		t.Errorf("initial powerUps has %d entries, want 0", got)
	}

	// Snapshots keep being streamed.
	readSnapshot()

	// The input path still reaches the engine: hold ArrowLeft and watch the
	// ship move left over the following snapshots.
	if err := conn.Write(ctx, websocket.MessageText, []byte(`{"key":"ArrowLeft","type":"keydown"}`)); err != nil {
		t.Fatalf("sending ArrowLeft keydown: %v", err)
	}
	movedLeft := false
	var lastX float64
	for i := 0; i < 20 && !movedLeft; i++ {
		snap := readSnapshot()
		lastX = jsonPlayerX(t, snap)
		if lastX < 31 {
			movedLeft = true
		}
	}
	if err := conn.Write(ctx, websocket.MessageText, []byte(`{"key":"ArrowLeft","type":"keyup"}`)); err != nil {
		t.Fatalf("sending ArrowLeft keyup: %v", err)
	}
	if !movedLeft {
		t.Fatalf("ship never moved left after ArrowLeft keydown (last x = %v)", lastX)
	}

	// Restart resets the ship, the score and the lives.
	if err := conn.Write(ctx, websocket.MessageText, []byte(`{"action":"restart"}`)); err != nil {
		t.Fatalf("sending restart: %v", err)
	}
	restarted := false
	for i := 0; i < 20 && !restarted; i++ {
		snap := readSnapshot()
		if jsonPlayerX(t, snap) == 32 &&
			jsonNumber(t, snap, "score") == 0 &&
			jsonNumber(t, snap, "lives") == 3 &&
			!jsonBool(t, snap, "gameOver") {
			restarted = true
		}
	}
	if !restarted {
		t.Fatal("restart did not reset the ship to x=32 with score 0 and 3 lives")
	}
}

// jsonNumber decodes a numeric snapshot field.
func jsonNumber(t *testing.T, snap map[string]json.RawMessage, key string) float64 {
	t.Helper()
	raw, ok := snap[key]
	if !ok {
		t.Fatalf("snapshot is missing key %q", key)
	}
	var v float64
	if err := json.Unmarshal(raw, &v); err != nil {
		t.Fatalf("snapshot key %q is not a number: %v (raw: %s)", key, err, raw)
	}
	return v
}

// jsonBool decodes a boolean snapshot field.
func jsonBool(t *testing.T, snap map[string]json.RawMessage, key string) bool {
	t.Helper()
	raw, ok := snap[key]
	if !ok {
		t.Fatalf("snapshot is missing key %q", key)
	}
	var v bool
	if err := json.Unmarshal(raw, &v); err != nil {
		t.Fatalf("snapshot key %q is not a boolean: %v (raw: %s)", key, err, raw)
	}
	return v
}

// jsonArray decodes an array snapshot field. A JSON null is accepted as an
// empty array so the test does not depend on nil-vs-empty slice details.
func jsonArray(t *testing.T, snap map[string]json.RawMessage, key string) []json.RawMessage {
	t.Helper()
	raw, ok := snap[key]
	if !ok {
		t.Fatalf("snapshot is missing key %q", key)
	}
	var arr []json.RawMessage
	if err := json.Unmarshal(raw, &arr); err != nil {
		t.Fatalf("snapshot key %q is not an array: %v (raw: %.200s)", key, err, raw)
	}
	return arr
}

func jsonPlayerX(t *testing.T, snap map[string]json.RawMessage) float64 {
	t.Helper()
	var player struct {
		X float64 `json:"x"`
	}
	raw, ok := snap["player"]
	if !ok {
		t.Fatal("snapshot is missing key \"player\"")
	}
	if err := json.Unmarshal(raw, &player); err != nil {
		t.Fatalf("player is not a {x} object: %v", err)
	}
	return player.X
}
