package game_test

// Contract exercised by this test suite
// ======================================
//
// The tests use only the exported engine API from spaceinvaders/internal/game.
//
// Coordinates are playfield cells: X grows to the right, Y grows downwards.
// The player sits at the bottom of the field and fires upwards (-Y); alien
// bombs travel downwards (+Y).
//
// game.Config fields:
//
//	Width, Height    playfield size
//	Rows, Cols       initial formation size
//	Tick             nominal tick; tests always pass dt explicitly to Step
//	PlayerSpeed      player cells per second while a direction is held
//	BulletSpeed      player bullet cells per second (upwards)
//	AlienBulletSpeed alien bomb cells per second (downwards)
//	AlienStep        horizontal cells moved per formation step
//	AlienStepEvery   interval between formation steps for a full formation;
//	                 the effective interval shrinks as aliens are destroyed
//	AlienDescend     cells the formation drops when it reverses at an edge
//	AlienFireEvery   base interval between alien shots
//	MaxAlienBullets  maximum number of simultaneous alien bombs
//
// Aliens() returns only the living aliens. Row 0 is the top row and
// Row Rows-1 is the bottom row. A player bullet fired while
// PlayerX() == alien.X kills the lowest living alien in that column.
// PlayerX() is clamped to [0, Width); a respawn places the player at
// Width/2. Scores are per row, classic Space Invaders style: the bottom
// row is 10, the middle row 20 and the top row 30.

import (
	"sort"
	"testing"
	"time"

	"spaceinvaders/internal/game"
)

// fixedRand is a Rand with a predictable answer. When hasValue is false it
// answers n-1, which keeps random events such as alien fire disabled. When
// hasValue is true it answers value (mod n), which forces the first choice.
type fixedRand struct {
	value    int
	hasValue bool
}

func (r fixedRand) Intn(n int) int {
	if n <= 0 {
		return 0
	}
	if !r.hasValue {
		return n - 1
	}
	v := r.value % n
	if v < 0 {
		v += n
	}
	return v
}

// seqRand is a deterministic pseudo-random Rand. Tests that need alien fire
// use it so they do not depend on a particular interpretation of one fixed
// value; it always produces a varied sequence.
type seqRand struct {
	state uint32
}

func (r *seqRand) Intn(n int) int {
	if n <= 0 {
		return 0
	}
	r.state = r.state*1664525 + 1013904223
	return int(r.state>>1) % n
}

func testConfig() game.Config {
	return game.Config{
		Width:            100,
		Height:           100,
		Rows:             3,
		Cols:             3,
		Tick:             10 * time.Millisecond,
		PlayerSpeed:      100, // one cell per Tick
		BulletSpeed:      100, // one cell per Tick
		AlienBulletSpeed: 50,  // half a cell per Tick
		AlienStep:        1,
		AlienStepEvery:   100 * time.Millisecond,
		AlienDescend:     2,
		AlienFireEvery:   time.Hour, // disabled unless a test overrides it
		MaxAlienBullets:  3,
	}
}

func newState(cfg game.Config) *game.State {
	return game.New(fixedRand{}, cfg)
}

func stepN(s *game.State, dt time.Duration, n int) {
	for i := 0; i < n; i++ {
		s.Step(dt)
	}
}

func absInt(n int) int {
	if n < 0 {
		return -n
	}
	return n
}

func uniqueSortedInts(in []int) []int {
	cp := append([]int(nil), in...)
	sort.Ints(cp)
	out := cp[:0]
	for _, v := range cp {
		if len(out) == 0 || out[len(out)-1] != v {
			out = append(out, v)
		}
	}
	return out
}

func rowYs(s *game.State) []int {
	ys := make([]int, 0, len(s.Aliens()))
	for _, a := range s.Aliens() {
		ys = append(ys, a.Y)
	}
	return uniqueSortedInts(ys)
}

func alienAt(s *game.State, row, col int) (game.Alien, bool) {
	for _, a := range s.Aliens() {
		if a.Row == row && a.Col == col {
			return a, true
		}
	}
	return game.Alien{}, false
}

// bottomAlienInColumn returns the living alien with the greatest Y (the one
// closest to the player) in the given column.
func bottomAlienInColumn(s *game.State, col int) (game.Alien, bool) {
	var best game.Alien
	found := false
	for _, a := range s.Aliens() {
		if a.Col != col {
			continue
		}
		if !found || a.Y > best.Y {
			best = a
			found = true
		}
	}
	return best, found
}

// movePlayerTo steers the player to target using the held-key actions. It
// accepts being one cell away, which keeps it robust against a single
// rounding step.
func movePlayerTo(t *testing.T, s *game.State, dt time.Duration, target int) {
	t.Helper()
	for i := 0; i < 10000; i++ {
		x := s.PlayerX()
		if absInt(x-target) <= 1 {
			return
		}
		if x < target {
			s.Apply(game.ActionRightDown)
		} else {
			s.Apply(game.ActionLeftDown)
		}
		s.Step(dt)
		s.Apply(game.ActionRightUp)
		s.Apply(game.ActionLeftUp)
	}
	t.Fatalf("could not move player to x=%d (stuck at %d)", target, s.PlayerX())
}

// movePlayerToEdge holds the given direction until the player stops moving
// (i.e. is clamped at that edge).
func movePlayerToEdge(t *testing.T, s *game.State, dt time.Duration, dir, up game.Action) int {
	t.Helper()
	s.Apply(dir)
	for i := 0; i < 10000; i++ {
		before := s.PlayerX()
		s.Step(dt)
		if s.PlayerX() == before {
			s.Apply(up)
			return before
		}
	}
	t.Fatalf("player never stopped moving")
	return 0
}

// fireOnce fires a single shot and steps until the score changes. It returns
// the number of points awarded by the shot. It fails the test when the shot
// does not hit anything within maxSteps.
func fireOnce(t *testing.T, s *game.State, dt time.Duration, maxSteps int) int {
	t.Helper()
	before := s.Score()
	s.Apply(game.ActionShoot)
	for i := 0; i < maxSteps; i++ {
		s.Step(dt)
		if s.Score() > before {
			return s.Score() - before
		}
	}
	t.Fatalf("shot did not hit an alien within %d steps (score=%d)", maxSteps, s.Score())
	return 0
}

// loseLives runs the simulation, steering the player under the lowest falling
// bomb, until want lives have been lost or the game ends. It returns the
// number of lives lost.
func loseLives(t *testing.T, s *game.State, cfg game.Config, want, maxSteps int) int {
	t.Helper()
	start := s.Lives()
	for i := 0; i < maxSteps && start-s.Lives() < want && !s.GameOver(); i++ {
		bombs := s.AlienBullets()
		if len(bombs) > 0 {
			target := bombs[0]
			for _, b := range bombs[1:] {
				if b.Y > target.Y {
					target = b
				}
			}
			x := s.PlayerX()
			if x < target.X {
				s.Apply(game.ActionRightDown)
			}
			if x > target.X {
				s.Apply(game.ActionLeftDown)
			}
		}
		s.Step(cfg.Tick)
		s.Apply(game.ActionRightUp)
		s.Apply(game.ActionLeftUp)
	}
	return start - s.Lives()
}

func TestNewInitialState(t *testing.T) {
	cfg := testConfig()
	s := newState(cfg)

	if got, want := s.PlayerX(), cfg.Width/2; got != want {
		t.Fatalf("PlayerX() = %d, want %d", got, want)
	}
	if got := s.Score(); got != 0 {
		t.Fatalf("Score() = %d, want 0", got)
	}
	if got := s.Lives(); got != 3 {
		t.Fatalf("Lives() = %d, want 3", got)
	}
	if got := s.Wave(); got != 1 {
		t.Fatalf("Wave() = %d, want 1", got)
	}
	if s.GameOver() {
		t.Fatal("GameOver() = true for a fresh game")
	}
	if got, want := len(s.Aliens()), cfg.Rows*cfg.Cols; got != want {
		t.Fatalf("len(Aliens()) = %d, want %d", got, want)
	}
	if _, ok := s.PlayerBullet(); ok {
		t.Fatal("PlayerBullet() reported a bullet in a fresh game")
	}
	if got := len(s.AlienBullets()); got != 0 {
		t.Fatalf("len(AlienBullets()) = %d, want 0", got)
	}
	if rows := rowYs(s); len(rows) != cfg.Rows {
		t.Fatalf("formation has %d distinct rows, want %d: %v", len(rows), cfg.Rows, rows)
	}
}

func TestPlayerMovesWhileKeyHeld(t *testing.T) {
	cfg := testConfig()
	cases := []struct {
		name      string
		down, up  game.Action
		direction int
	}{
		{"left", game.ActionLeftDown, game.ActionLeftUp, -1},
		{"right", game.ActionRightDown, game.ActionRightUp, +1},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			s := newState(cfg)
			start := s.PlayerX()

			s.Apply(tc.down)
			s.Step(cfg.Tick)
			if got, want := s.PlayerX(), start+tc.direction; got != want {
				t.Fatalf("after one held tick PlayerX() = %d, want %d", got, want)
			}
			s.Step(cfg.Tick)
			if got, want := s.PlayerX(), start+2*tc.direction; got != want {
				t.Fatalf("after two held ticks PlayerX() = %d, want %d", got, want)
			}

			s.Apply(tc.up)
			stopped := s.PlayerX()
			stepN(s, cfg.Tick, 5)
			if got := s.PlayerX(); got != stopped {
				t.Fatalf("player kept moving after key release: %d -> %d", stopped, got)
			}
		})
	}
}

func TestPlayerIsClampedAtBothEdges(t *testing.T) {
	cfg := testConfig()
	cases := []struct {
		name     string
		down, up game.Action
	}{
		{"left", game.ActionLeftDown, game.ActionLeftUp},
		{"right", game.ActionRightDown, game.ActionRightUp},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			s := newState(cfg)
			edge := movePlayerToEdge(t, s, cfg.Tick, tc.down, tc.up)

			if edge < 0 || edge >= cfg.Width {
				t.Fatalf("player left the field: x=%d width=%d", edge, cfg.Width)
			}
			// Holding the key at the edge must not push the player further out.
			s.Apply(tc.down)
			stepN(s, cfg.Tick, 20)
			s.Apply(tc.up)
			if got := s.PlayerX(); got != edge {
				t.Fatalf("player moved past the edge: x=%d, edge=%d", got, edge)
			}
		})
	}
}

func TestShootCreatesOneBulletAndRejectsASecondShot(t *testing.T) {
	cfg := testConfig()
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Hour
	s := newState(cfg)

	s.Apply(game.ActionShoot)
	s.Step(cfg.Tick)
	first, ok := s.PlayerBullet()
	if !ok {
		t.Fatal("PlayerBullet() = false after shooting")
	}
	if first.X != s.PlayerX() {
		t.Fatalf("bullet x=%d, want player x=%d", first.X, s.PlayerX())
	}

	s.Step(cfg.Tick)
	second, ok := s.PlayerBullet()
	if !ok {
		t.Fatal("bullet disappeared after one step")
	}
	if second.Y >= first.Y {
		t.Fatalf("bullet did not travel upwards: y %d -> %d", first.Y, second.Y)
	}

	// A second shot while a bullet is in flight must be ignored: the existing
	// bullet keeps travelling and is not reset to the player's position.
	s.Apply(game.ActionShoot)
	s.Step(cfg.Tick)
	third, ok := s.PlayerBullet()
	if !ok {
		t.Fatal("in-flight bullet disappeared after a second shoot action")
	}
	if third.Y >= second.Y {
		t.Fatalf("second shot reset the in-flight bullet: y %d -> %d", second.Y, third.Y)
	}
}
