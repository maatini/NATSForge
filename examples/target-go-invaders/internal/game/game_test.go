package game

import (
	"math"
	"reflect"
	"testing"
)

// This suite is deliberately package-internal so that collision and end-of-game
// scenarios can be set up deterministically without sleeping on wall-clock time.
//
// It therefore fixes the following minimal layout. The implementation must keep
// these names so the tests can place actors on the board:
//
//	type Game struct {
//	    player        Rect
//	    aliens        []Alien
//	    playerBullets []Rect
//	    alienBullets  []Rect
//	    score         int
//	    lives         int
//	    status        Status
//	}
//
//	type Rect struct{ X, Y, W, H float64 }
//	type Alien struct {
//	    Rect
//	    Row   int
//	    Alive bool
//	}
//
// All game logic is advanced with Step(dt); the tests never use real time.

const eps = 1e-6

func countAlive(aliens []Alien) int {
	n := 0
	for _, a := range aliens {
		if a.Alive {
			n++
		}
	}
	return n
}

func nearlyEqual(a, b float64) bool {
	return math.Abs(a-b) <= eps
}

func TestNewInitialState(t *testing.T) {
	g := New(42)
	s := g.Snapshot()

	if s.Status != Playing {
		t.Fatalf("new game status = %v, want Playing", s.Status)
	}
	if s.Score != 0 {
		t.Errorf("new game score = %d, want 0", s.Score)
	}
	if s.Lives != 3 {
		t.Errorf("new game lives = %d, want 3", s.Lives)
	}
	if len(s.Aliens) != 40 {
		t.Errorf("new game has %d aliens, want 40", len(s.Aliens))
	}
	if got := countAlive(s.Aliens); got != 40 {
		t.Errorf("new game has %d alive aliens, want 40", got)
	}
	if s.Width <= 0 || s.Height <= 0 {
		t.Fatalf("board size = %vx%v, want positive dimensions", s.Width, s.Height)
	}
	if s.Player.W <= 0 || s.Player.H <= 0 {
		t.Fatalf("player size = %vx%v, want positive dimensions", s.Player.W, s.Player.H)
	}
	if s.Player.X < -eps || s.Player.X+s.Player.W > s.Width+eps {
		t.Errorf("player x-range [%v, %v] outside board width %v", s.Player.X, s.Player.X+s.Player.W, s.Width)
	}
	if s.Player.Y < -eps || s.Player.Y+s.Player.H > s.Height+eps {
		t.Errorf("player y-range [%v, %v] outside board height %v", s.Player.Y, s.Player.Y+s.Player.H, s.Height)
	}
	if len(s.PlayerBullets) != 0 || len(s.AlienBullets) != 0 {
		t.Errorf("new game starts with bullets: %d player, %d alien", len(s.PlayerBullets), len(s.AlienBullets))
	}
}

func TestOverlaps(t *testing.T) {
	if !Overlaps(Rect{X: 0, Y: 0, W: 10, H: 10}, Rect{X: 5, Y: 5, W: 10, H: 10}) {
		t.Error("Overlaps returned false for intersecting rectangles")
	}
	if Overlaps(Rect{X: 0, Y: 0, W: 10, H: 10}, Rect{X: 20, Y: 20, W: 5, H: 5}) {
		t.Error("Overlaps returned true for disjoint rectangles")
	}
	if Overlaps(Rect{X: 0, Y: 0, W: 10, H: 10}, Rect{X: 0, Y: 20, W: 10, H: 10}) {
		t.Error("Overlaps returned true for vertically separated rectangles")
	}
}

func TestPlayerMovesAndClampsToBoard(t *testing.T) {
	tests := []struct {
		name string
		dir  int
	}{
		{"right", 1},
		{"left", -1},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			g := New(1)
			startX := g.Snapshot().Player.X

			g.SetMove(tc.dir, true)
			for i := 0; i < 60; i++ {
				g.Step(0.05)
			}
			s := g.Snapshot()

			if s.Status != Playing {
				t.Fatalf("status = %v after moving, want Playing", s.Status)
			}
			if tc.dir > 0 && s.Player.X <= startX+eps {
				t.Errorf("player did not move right: start x=%v, now x=%v", startX, s.Player.X)
			}
			if tc.dir < 0 && s.Player.X >= startX-eps {
				t.Errorf("player did not move left: start x=%v, now x=%v", startX, s.Player.X)
			}
			if s.Player.X < -eps {
				t.Errorf("player moved past left edge: x=%v", s.Player.X)
			}
			if s.Player.X+s.Player.W > s.Width+eps {
				t.Errorf("player moved past right edge: x+width=%v, board width=%v", s.Player.X+s.Player.W, s.Width)
			}
		})
	}
}

func TestPlayerStopsWhenMoveReleased(t *testing.T) {
	g := New(2)

	g.SetMove(1, true)
	for i := 0; i < 10; i++ {
		g.Step(0.05)
	}
	g.SetMove(1, false)

	before := g.Snapshot()
	for i := 0; i < 10; i++ {
		g.Step(0.05)
	}
	after := g.Snapshot()

	if after.Status != Playing {
		t.Fatalf("status = %v, want Playing", after.Status)
	}
	if !nearlyEqual(before.Player.X, after.Player.X) {
		t.Errorf("player kept moving after release: before x=%v, after x=%v", before.Player.X, after.Player.X)
	}
}

func TestFireRespectsCooldownAndBulletLimit(t *testing.T) {
	g := New(3)

	g.RequestFire()
	g.Step(0.05)
	if got := len(g.Snapshot().PlayerBullets); got != 1 {
		t.Fatalf("after first fire: %d player bullets, want 1", got)
	}

	// Firing again during the cooldown must not create a second bullet.
	g.RequestFire()
	g.Step(0.05)
	if got := len(g.Snapshot().PlayerBullets); got != 1 {
		t.Fatalf("during cooldown: %d player bullets, want 1", got)
	}

	// Advance past the 0.30s cooldown, then firing works again.
	for i := 0; i < 7; i++ {
		g.Step(0.05)
	}
	g.RequestFire()
	g.Step(0.05)
	if got := len(g.Snapshot().PlayerBullets); got != 2 {
		t.Fatalf("after cooldown: %d player bullets, want 2", got)
	}

	// A third bullet must not appear while two are in flight.
	for i := 0; i < 7; i++ {
		g.Step(0.05)
	}
	g.RequestFire()
	g.Step(0.05)
	if got := len(g.Snapshot().PlayerBullets); got != 2 {
		t.Errorf("bullet limit exceeded: %d player bullets, want at most 2", got)
	}
}

func TestPlayerBulletDestroysAlienAndScores(t *testing.T) {
	g := New(4)
	g.playerBullets = nil
	g.alienBullets = nil

	// Single alien directly above the player, with a bullet already overlapping it.
	g.aliens = []Alien{{
		Rect:  Rect{X: 100, Y: 100, W: 32, H: 24},
		Row:   0,
		Alive: true,
	}}
	g.playerBullets = []Rect{{X: 110, Y: 118, W: 4, H: 10}}

	g.Step(0.01)
	s := g.Snapshot()

	if s.Score != 10 {
		t.Errorf("score after destroying an alien = %d, want 10", s.Score)
	}
	if got := countAlive(s.Aliens); got != 0 {
		t.Errorf("alive aliens after hit = %d, want 0", got)
	}
	if got := len(s.PlayerBullets); got != 0 {
		t.Errorf("player bullets after hit = %d, want 0 (bullet consumed)", got)
	}
}

func TestFormationReversesAtEdgeAndDrops(t *testing.T) {
	g := New(5)
	g.playerBullets = nil
	g.alienBullets = nil

	// Determine the formation's current travel direction, then park a single
	// alien right at the corresponding edge.
	startX := g.aliens[0].X
	g.Step(0.05)
	dir := 1.0
	if g.aliens[0].X < startX {
		dir = -1
	}

	s := g.Snapshot()
	var edgeX float64
	if dir > 0 {
		edgeX = s.Width - 32 - 0.5
	} else {
		edgeX = 0.5
	}
	g.aliens = []Alien{{
		Rect:  Rect{X: edgeX, Y: 120, W: 32, H: 24},
		Row:   0,
		Alive: true,
	}}

	y0 := g.aliens[0].Y
	for i := 0; i < 10; i++ {
		g.Step(0.05)
	}
	s = g.Snapshot()

	if s.Status != Playing {
		t.Fatalf("status = %v, want Playing", s.Status)
	}
	if len(s.Aliens) != 1 {
		t.Fatalf("formation size = %d, want 1", len(s.Aliens))
	}
	if s.Aliens[0].Y <= y0+eps {
		t.Errorf("formation did not drop after reaching the edge: y before=%v, after=%v", y0, s.Aliens[0].Y)
	}
	if s.Aliens[0].X < -eps || s.Aliens[0].X+s.Aliens[0].W > s.Width+eps {
		t.Errorf("alien left the board: x-range [%v, %v], width=%v",
			s.Aliens[0].X, s.Aliens[0].X+s.Aliens[0].W, s.Width)
	}
}

func TestFormationSpeedsUpAsAliensDie(t *testing.T) {
	full := New(6)
	thinned := New(6)

	if len(full.aliens) < 2 {
		t.Fatalf("expected more than one alien, got %d", len(full.aliens))
	}
	// Keep exactly one alien (the same one) so speed derived from the
	// remaining formation must increase.
	thinned.aliens = thinned.aliens[:1]

	xFull := full.aliens[0].X
	xThin := thinned.aliens[0].X

	full.Step(0.05)
	thinned.Step(0.05)

	dFull := math.Abs(full.aliens[0].X - xFull)
	dThin := math.Abs(thinned.aliens[0].X - xThin)

	if dFull <= eps {
		t.Fatalf("formation did not move at all: delta=%v", dFull)
	}
	if dThin <= dFull+eps {
		t.Errorf("formation speed did not increase as aliens died: full delta=%v, one-alien delta=%v", dFull, dThin)
	}
}

func TestAlienBulletHitsPlayer(t *testing.T) {
	g := New(7)
	g.alienBullets = nil

	s := g.Snapshot()
	overlap := Rect{
		X: s.Player.X + s.Player.W/2 - 2,
		Y: s.Player.Y + s.Player.H/2 - 5,
		W: 4,
		H: 10,
	}
	g.alienBullets = []Rect{overlap}

	g.Step(0.01)
	s = g.Snapshot()

	if s.Lives != 2 {
		t.Errorf("lives after alien bullet hit = %d, want 2", s.Lives)
	}
	if got := len(s.AlienBullets); got != 0 {
		t.Errorf("alien bullets after hitting player = %d, want 0", got)
	}
}

func TestMultipleAlienBulletsInOneTickCostOnlyOneLife(t *testing.T) {
	g := New(8)
	g.alienBullets = nil

	s := g.Snapshot()
	cy := s.Player.Y + s.Player.H/2
	cx := s.Player.X + s.Player.W/2
	g.alienBullets = []Rect{
		{X: cx - 10, Y: cy - 5, W: 4, H: 10},
		{X: cx, Y: cy - 5, W: 4, H: 10},
		{X: cx + 10, Y: cy - 5, W: 4, H: 10},
	}

	g.Step(0.01)
	s = g.Snapshot()

	if s.Lives != 2 {
		t.Errorf("lives after three simultaneous hits = %d, want 2 (only one life per tick)", s.Lives)
	}
	if got := len(s.AlienBullets); got != 0 {
		t.Errorf("alien bullets after a hit = %d, want 0 (cleared)", got)
	}
}

func TestGameOverWhenLivesReachZeroAndStateFreezes(t *testing.T) {
	g := New(9)
	g.lives = 1
	g.alienBullets = nil

	s := g.Snapshot()
	g.alienBullets = []Rect{{
		X: s.Player.X + s.Player.W/2 - 2,
		Y: s.Player.Y + s.Player.H/2 - 5,
		W: 4,
		H: 10,
	}}
	g.Step(0.01)

	s = g.Snapshot()
	if s.Status != GameOver {
		t.Fatalf("status after losing last life = %v, want GameOver", s.Status)
	}
	if s.Lives != 0 {
		t.Errorf("lives = %d, want 0", s.Lives)
	}

	before := g.Snapshot()
	g.SetMove(1, true)
	g.RequestFire()
	for i := 0; i < 10; i++ {
		g.Step(0.05)
	}
	after := g.Snapshot()

	if !reflect.DeepEqual(before, after) {
		t.Errorf("game state changed after GameOver:\nbefore=%+v\nafter=%+v", before, after)
	}
}

func TestGameOverWhenAlienReachesPlayerLine(t *testing.T) {
	g := New(10)
	g.alienBullets = nil

	s := g.Snapshot()
	g.aliens = []Alien{{
		Rect:  Rect{X: s.Player.X, Y: s.Player.Y - 10, W: 32, H: 24},
		Row:   0,
		Alive: true,
	}}

	g.Step(0.05)
	if got := g.Snapshot().Status; got != GameOver {
		t.Errorf("status when an alien reaches the player line = %v, want GameOver", got)
	}
}

func TestWonWhenAllAliensDestroyed(t *testing.T) {
	g := New(11)
	g.alienBullets = nil
	g.playerBullets = nil
	g.aliens = nil

	g.Step(0.05)
	if got := g.Snapshot().Status; got != Won {
		t.Fatalf("status with no aliens left = %v, want Won", got)
	}

	before := g.Snapshot()
	g.Step(0.05)
	if after := g.Snapshot(); !reflect.DeepEqual(before, after) {
		t.Errorf("game state changed after Won:\nbefore=%+v\nafter=%+v", before, after)
	}
}

func TestResetRestoresInitialState(t *testing.T) {
	fresh := New(12).Snapshot()

	g := New(12)
	g.score = 99
	g.lives = 0
	g.status = GameOver
	g.player.X = 5
	g.aliens = g.aliens[:3]
	g.playerBullets = []Rect{{X: 1, Y: 1, W: 4, H: 10}}
	g.alienBullets = []Rect{{X: 2, Y: 2, W: 4, H: 10}}

	g.Reset()
	s := g.Snapshot()

	if s.Status != Playing {
		t.Errorf("status after Reset = %v, want Playing", s.Status)
	}
	if s.Score != 0 {
		t.Errorf("score after Reset = %d, want 0", s.Score)
	}
	if s.Lives != 3 {
		t.Errorf("lives after Reset = %d, want 3", s.Lives)
	}
	if len(s.Aliens) != len(fresh.Aliens) {
		t.Errorf("aliens after Reset = %d, want %d", len(s.Aliens), len(fresh.Aliens))
	}
	if got := countAlive(s.Aliens); got != len(fresh.Aliens) {
		t.Errorf("alive aliens after Reset = %d, want %d", got, len(fresh.Aliens))
	}
	if len(s.PlayerBullets) != 0 || len(s.AlienBullets) != 0 {
		t.Errorf("bullets after Reset = %d player, %d alien, want 0 and 0",
			len(s.PlayerBullets), len(s.AlienBullets))
	}
	if s.Player != fresh.Player {
		t.Errorf("player after Reset = %+v, want initial %+v", s.Player, fresh.Player)
	}
}

func TestSnapshotReturnsAnIsolatedCopy(t *testing.T) {
	g := New(13)
	s := g.Snapshot()
	if len(s.Aliens) == 0 {
		t.Fatal("new game has no aliens")
	}

	s.Aliens[0].Alive = false
	s.Player.X = -1000

	again := g.Snapshot()
	if !again.Aliens[0].Alive {
		t.Error("mutating a Snapshot alien affected the game state")
	}
	if again.Player.X == -1000 {
		t.Error("mutating a Snapshot player affected the game state")
	}
}

func TestDeterminism(t *testing.T) {
	run := func() State {
		g := New(1234)
		g.SetMove(1, true)
		g.RequestFire()
		for i := 0; i < 20; i++ {
			g.Step(0.05)
		}
		g.SetMove(1, false)
		g.SetMove(-1, true)
		for i := 0; i < 20; i++ {
			g.Step(0.05)
		}
		return g.Snapshot()
	}

	a := run()
	b := run()
	if !reflect.DeepEqual(a, b) {
		t.Error("same seed and same inputs produced different snapshots")
	}
}
