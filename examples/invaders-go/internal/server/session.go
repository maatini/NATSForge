package server

import (
	"context"
	"encoding/json"
	"math/rand"
	"net/http"
	"time"

	"github.com/coder/websocket"

	"spaceinvaders/internal/game"
)

const (
	readLimit    = 4096
	writeTimeout = 3 * time.Second
	actionQueue  = 64
)

type wsMessage struct {
	Key    string `json:"key"`
	Type   string `json:"type"`
	Action string `json:"action"`
}

// Snapshot JSON contract ------------------------------------------------

type playerSnapshot struct {
	X float64 `json:"x"`
	Y float64 `json:"y"`
}

type alienSnapshot struct {
	Row int     `json:"row"`
	Col int     `json:"col"`
	X   float64 `json:"x"`
	Y   float64 `json:"y"`
}

type projectileSnapshot struct {
	ID int     `json:"id"`
	X  float64 `json:"x"`
	Y  float64 `json:"y"`
}

type ufoSnapshot struct {
	ID int     `json:"id"`
	X  float64 `json:"x"`
	Y  float64 `json:"y"`
}

type bunkerSnapshot struct {
	X      int    `json:"x"`
	Y      int    `json:"y"`
	Width  int    `json:"width"`
	Height int    `json:"height"`
	Cells  []bool `json:"cells"`
}

type powerUpSnapshot struct {
	ID int     `json:"id"`
	X  float64 `json:"x"`
	Y  float64 `json:"y"`
}

type snapshot struct {
	Seq            int                  `json:"seq"`
	TickMs         int64                `json:"tickMs"`
	Width          int                  `json:"width"`
	Height         int                  `json:"height"`
	Score          int                  `json:"score"`
	Lives          int                  `json:"lives"`
	Wave           int                  `json:"wave"`
	GameOver       bool                 `json:"gameOver"`
	Player         playerSnapshot       `json:"player"`
	Aliens         []alienSnapshot      `json:"aliens"`
	PlayerBullets  []projectileSnapshot `json:"playerBullets"`
	AlienBombs     []projectileSnapshot `json:"alienBombs"`
	UFO            *ufoSnapshot         `json:"ufo"`
	Bunkers        []bunkerSnapshot     `json:"bunkers"`
	PowerUps       []powerUpSnapshot    `json:"powerUps"`
	RapidFireMs    int64                `json:"rapidFireMs"`
	FormationPhase int                  `json:"formationPhase"`
}

// buildSnapshot turns the engine state into the JSON payload sent to clients.
func buildSnapshot(state *game.State, cfg game.Config, seq int) snapshot {
	px, py := state.PlayerPosition()
	snap := snapshot{
		Seq:            seq,
		TickMs:         cfg.Tick.Milliseconds(),
		Width:          cfg.Width,
		Height:         cfg.Height,
		Score:          state.Score(),
		Lives:          state.Lives(),
		Wave:           state.Wave(),
		GameOver:       state.GameOver(),
		Player:         playerSnapshot{X: px, Y: py},
		Aliens:         make([]alienSnapshot, 0),
		PlayerBullets:  make([]projectileSnapshot, 0),
		AlienBombs:     make([]projectileSnapshot, 0),
		Bunkers:        make([]bunkerSnapshot, 0),
		PowerUps:       make([]powerUpSnapshot, 0),
		RapidFireMs:    state.RapidFireRemaining().Milliseconds(),
		FormationPhase: state.FormationPhase(),
	}

	for _, a := range state.Aliens() {
		snap.Aliens = append(snap.Aliens, alienSnapshot{
			Row: a.Row,
			Col: a.Col,
			X:   float64(a.X),
			Y:   float64(a.Y),
		})
	}

	for _, b := range state.PlayerBullets() {
		snap.PlayerBullets = append(snap.PlayerBullets, projectileSnapshot{ID: b.ID, X: b.X, Y: b.Y})
	}
	for _, b := range state.AlienBulletViews() {
		snap.AlienBombs = append(snap.AlienBombs, projectileSnapshot{ID: b.ID, X: b.X, Y: b.Y})
	}

	if u, ok := state.UFOView(); ok {
		snap.UFO = &ufoSnapshot{ID: u.ID, X: u.X, Y: u.Y}
	}

	for _, b := range state.Bunkers() {
		snap.Bunkers = append(snap.Bunkers, bunkerSnapshot{
			X:      b.X,
			Y:      b.Y,
			Width:  b.Width,
			Height: b.Height,
			Cells:  b.Cells,
		})
	}

	for _, p := range state.PowerUps() {
		snap.PowerUps = append(snap.PowerUps, powerUpSnapshot{ID: p.ID, X: p.X, Y: p.Y})
	}

	return snap
}

func (s *server) handleWebSocket(w http.ResponseWriter, r *http.Request) {
	conn, err := websocket.Accept(w, r, &websocket.AcceptOptions{})
	if err != nil {
		// Accept already wrote an HTTP error response.
		return
	}

	s.logger.Info("websocket connected", "remote", r.RemoteAddr)
	defer s.logger.Info("websocket closed", "remote", r.RemoteAddr)
	s.serveSession(r.Context(), conn)
}

// serveSession owns one game for the lifetime of the WebSocket connection. A
// single goroutine ticks the simulation and writes JSON snapshots; a reader
// goroutine only decodes input into an action queue.
func (s *server) serveSession(ctx context.Context, conn *websocket.Conn) {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	defer conn.Close(websocket.StatusNormalClosure, "")

	cfg := game.DefaultConfig()
	state := game.New(serverRand{}, cfg)

	actions := make(chan game.Action, actionQueue)
	readErr := make(chan error, 1)
	go readActions(ctx, conn, actions, readErr)

	ticker := time.NewTicker(cfg.Tick)
	defer ticker.Stop()

	seq := 0
	for {
		select {
		case <-ctx.Done():
			return
		case <-readErr:
			return
		case <-ticker.C:
			drainActions(actions, state)
			state.Step(cfg.Tick)

			payload, err := json.Marshal(buildSnapshot(state, cfg, seq))
			if err != nil {
				s.logger.Error("encoding snapshot", "err", err)
				return
			}
			seq++

			writeCtx, writeCancel := context.WithTimeout(ctx, writeTimeout)
			err = conn.Write(writeCtx, websocket.MessageText, payload)
			writeCancel()
			if err != nil {
				return
			}
		}
	}
}

func readActions(ctx context.Context, conn *websocket.Conn, out chan<- game.Action, done chan<- error) {
	conn.SetReadLimit(readLimit)
	for {
		_, data, err := conn.Read(ctx)
		if err != nil {
			done <- err
			return
		}
		for _, action := range decodeActions(data) {
			select {
			case out <- action:
			default:
				// The writer is behind; dropping redundant input is safe.
			}
		}
	}
}

func drainActions(actions <-chan game.Action, state *game.State) {
	for {
		select {
		case action := <-actions:
			state.Apply(action)
		default:
			return
		}
	}
}

// decodeActions turns one client message into zero or more engine actions.
// Messages that are not JSON, or carry an unknown key, are ignored.
func decodeActions(data []byte) []game.Action {
	var msg wsMessage
	if err := json.Unmarshal(data, &msg); err != nil {
		return nil
	}
	if msg.Action == "restart" {
		return []game.Action{game.ActionRestart}
	}
	switch msg.Type {
	case "keydown", "keyup":
		if action, ok := keyAction(msg.Key, msg.Type); ok {
			return []game.Action{action}
		}
	}
	return nil
}

func keyAction(key, eventType string) (game.Action, bool) {
	down := eventType == "keydown"
	switch key {
	case "ArrowLeft", "a", "A":
		if down {
			return game.ActionLeftDown, true
		}
		return game.ActionLeftUp, true
	case "ArrowRight", "d", "D":
		if down {
			return game.ActionRightDown, true
		}
		return game.ActionRightUp, true
	case " ", "Space", "Spacebar":
		if down {
			return game.ActionShoot, true
		}
	case "r", "R":
		if down {
			return game.ActionRestart, true
		}
	}
	return 0, false
}

type serverRand struct{}

func (serverRand) Intn(n int) int {
	if n <= 0 {
		return 0
	}
	return rand.Intn(n)
}
