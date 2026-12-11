package game_test

import (
	"testing"
	"time"

	"spaceinvaders/internal/game"
)

func TestFormationMovesAndReversesAtTheEdge(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 1
	cfg.Cols = 2
	cfg.Width = 40
	cfg.Height = 100
	cfg.AlienStep = 1
	cfg.AlienStepEvery = cfg.Tick
	cfg.AlienDescend = 2
	cfg.AlienFireEvery = time.Hour
	s := newState(cfg)

	ref, ok := alienAt(s, 0, 0)
	if !ok {
		t.Fatal("reference alien missing from the initial formation")
	}
	startY := ref.Y
	prevX := ref.X
	direction := 0
	reversed := false
	moved := false

	for i := 0; i < 10000 && !reversed; i++ {
		s.Step(cfg.Tick)
		cur, ok := alienAt(s, 0, 0)
		if !ok {
			t.Fatal("reference alien disappeared while the formation was moving")
		}
		dx := cur.X - prevX
		if dx != 0 {
			moved = true
			sign := 1
			if dx < 0 {
				sign = -1
			}
			if direction != 0 && sign != direction {
				reversed = true
				break
			}
			direction = sign
		}
		prevX = cur.X
	}

	if !moved {
		t.Fatal("formation never moved horizontally")
	}
	if !reversed {
		t.Fatal("formation never reversed direction at a field edge")
	}

	descended := false
	for i := 0; i < 200; i++ {
		s.Step(cfg.Tick)
		cur, ok := alienAt(s, 0, 0)
		if !ok {
			t.Fatal("reference alien disappeared after the reversal")
		}
		if cur.Y > startY {
			descended = true
			break
		}
	}
	if !descended {
		t.Fatalf("formation reversed at the edge without descending: y stayed at %d", startY)
	}
	if cur, ok := alienAt(s, 0, 0); ok {
		if cur.X < 0 || cur.X >= cfg.Width {
			t.Fatalf("alien left the field after the reversal: x=%d width=%d", cur.X, cfg.Width)
		}
	}
}

// horizontalTravel measures how far the given alien moves horizontally over a
// fixed number of simulation steps. It works for both continuous movement and
// discrete formation steps because it sums the per-step deltas.
func horizontalTravel(s *game.State, cfg game.Config, steps, row, col int) int {
	prev, ok := alienAt(s, row, col)
	if !ok {
		return -1
	}
	total := 0
	for i := 0; i < steps; i++ {
		s.Step(cfg.Tick)
		cur, ok := alienAt(s, row, col)
		if !ok {
			return -1
		}
		total += absInt(cur.X - prev.X)
		prev = cur
	}
	return total
}

func TestFormationSpeedsUpAsAliensDie(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 2
	cfg.Cols = 2
	cfg.Width = 400
	cfg.Height = 100
	cfg.AlienStep = 1
	cfg.AlienStepEvery = time.Second
	cfg.AlienDescend = 1
	cfg.AlienFireEvery = time.Hour
	cfg.BulletSpeed = 200 // two cells per Tick, keeping the shot drift small
	s := newState(cfg)

	// Row 0 / Col 1 is never shot at, so it can be used as a reference.
	if _, ok := alienAt(s, 0, 1); !ok {
		t.Fatal("reference alien missing from the initial formation")
	}

	before := horizontalTravel(s, cfg, 500, 0, 1)
	if before <= 0 {
		t.Fatalf("formation did not move during the baseline window (travel=%d)", before)
	}

	// Destroy both aliens in column 0; the formation is then half empty.
	for i := 0; i < 2; i++ {
		target, ok := bottomAlienInColumn(s, 0)
		if !ok {
			t.Fatalf("column 0 was empty after %d kills", i)
		}
		movePlayerTo(t, s, cfg.Tick, target.X)
		fireOnce(t, s, cfg.Tick, 5000)
	}
	if alive := len(s.Aliens()); alive != 2 {
		t.Fatalf("len(Aliens()) = %d after two kills, want 2", alive)
	}
	if _, ok := alienAt(s, 0, 1); !ok {
		t.Fatal("reference alien was destroyed while clearing column 0")
	}

	after := horizontalTravel(s, cfg, 500, 0, 1)
	if after <= before {
		t.Fatalf("formation did not speed up as aliens died: travel before=%d, after=%d", before, after)
	}
}

func TestOnlyTheLowestAlienInAColumnFires(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 3
	cfg.Cols = 2
	cfg.Width = 120
	cfg.Height = 120
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Nanosecond
	cfg.AlienBulletSpeed = 1 // effectively stationary during this test
	cfg.MaxAlienBullets = 3
	s := game.New(&seqRand{}, cfg)

	var bombs []game.Bullet
	for i := 0; i < 200 && len(bombs) == 0; i++ {
		s.Step(cfg.Tick)
		bombs = s.AlienBullets()
	}
	if len(bombs) == 0 {
		t.Fatal("no alien bomb was fired")
	}
	b := bombs[0]

	ys := rowYs(s) // ascending; the last entry is the bottom row
	if len(ys) < 2 {
		t.Fatalf("need at least two distinct rows, got %v", ys)
	}
	lowestY := ys[len(ys)-1]
	secondY := ys[len(ys)-2]

	var lowest game.Alien
	found := false
	for _, a := range s.Aliens() {
		if a.Y != lowestY {
			continue
		}
		if !found || absInt(a.X-b.X) < absInt(lowest.X-b.X) {
			lowest = a
			found = true
		}
	}
	if !found {
		t.Fatal("no alien in the bottom row")
	}
	// Allow for differing sprite references (centre vs edge); the bomb must
	// still be in the column of the bottom-row alien we matched.
	if spacingLimit := cfg.Width / (cfg.Cols * 2); absInt(lowest.X-b.X) > spacingLimit {
		t.Fatalf("bomb x=%d does not belong to the bottom-row column at x=%d (tolerance %d)",
			b.X, lowest.X, spacingLimit)
	}
	if absInt(b.Y-lowestY) >= absInt(b.Y-secondY) {
		t.Fatalf("bomb y=%d is not closest to the bottom row (y=%d; row above y=%d): only the lowest alien may fire",
			b.Y, lowestY, secondY)
	}
}
