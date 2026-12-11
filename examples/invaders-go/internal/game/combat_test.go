package game_test

import (
	"testing"
	"time"

	"spaceinvaders/internal/game"
)

func TestBulletKillsTheLowestAlienAndScoresByRow(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 3
	cfg.Cols = 1
	cfg.Width = 100
	cfg.Height = 100
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Hour
	cfg.BulletSpeed = 100 // one cell per Tick, so nothing is tunnelled through
	s := newState(cfg)

	cases := []struct {
		row       int
		wantDelta int
	}{
		{2, 10}, // bottom row
		{1, 20}, // middle row
		{0, 30}, // top row
	}

	wantScore := 0
	for _, tc := range cases {
		target, ok := alienAt(s, tc.row, 0)
		if !ok {
			t.Fatalf("alien row=%d col=0 is missing before being shot", tc.row)
		}
		movePlayerTo(t, s, cfg.Tick, target.X)

		got := fireOnce(t, s, cfg.Tick, 5000)
		if got != tc.wantDelta {
			t.Fatalf("killing row %d awarded %d points, want %d", tc.row, got, tc.wantDelta)
		}
		wantScore += tc.wantDelta
		if s.Score() != wantScore {
			t.Fatalf("Score() = %d after killing row %d, want %d", s.Score(), tc.row, wantScore)
		}
		if _, ok := alienAt(s, tc.row, 0); ok {
			t.Fatalf("row %d alien is still alive; the shot did not kill the lowest alien in the column", tc.row)
		}
	}

	if alive := len(s.Aliens()); alive != 0 {
		t.Fatalf("len(Aliens()) = %d after clearing the column, want 0", alive)
	}
}

func TestAlienBombHitsPlayerAndRespawns(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 1
	cfg.Cols = 2
	cfg.Width = 100
	cfg.Height = 60
	cfg.PlayerSpeed = 100 // one cell per Tick
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Nanosecond
	cfg.AlienBulletSpeed = 200 // two cells per Tick
	cfg.MaxAlienBullets = 1
	s := game.New(&seqRand{}, cfg)

	lost := loseLives(t, s, cfg, 1, 50000)
	if lost != 1 {
		t.Fatalf("lost %d lives while steering into bombs, want 1 (lives=%d, gameOver=%v)",
			lost, s.Lives(), s.GameOver())
	}
	if got := s.Lives(); got != 2 {
		t.Fatalf("Lives() = %d after a bomb hit, want 2", got)
	}
	if s.GameOver() {
		t.Fatal("GameOver() = true with two lives left")
	}
	if got, want := s.PlayerX(), cfg.Width/2; got != want {
		t.Fatalf("PlayerX() = %d after a hit, want the respawn position %d", got, want)
	}
	// The game must keep running after the respawn.
	s.Apply(game.ActionRightDown)
	s.Step(cfg.Tick)
	s.Apply(game.ActionRightUp)
	if s.GameOver() {
		t.Fatal("game ended immediately after a respawn")
	}
}

func TestAlienBombsAreCappedAndRemovedBelowTheField(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 1
	cfg.Cols = 1
	cfg.Width = 100
	cfg.Height = 100
	cfg.PlayerSpeed = 1000 // ten cells per Tick, to clear the firing column fast
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Nanosecond
	cfg.AlienBulletSpeed = 1000 // ten cells per Tick
	cfg.MaxAlienBullets = 2
	s := game.New(&seqRand{}, cfg)

	// Park the player at the edge furthest from the alien column so the bombs
	// never hit the player during this test.
	nearLeft := false
	for _, a := range s.Aliens() {
		if a.X < cfg.Width/4 {
			nearLeft = true
		}
	}
	if nearLeft {
		movePlayerToEdge(t, s, cfg.Tick, game.ActionRightDown, game.ActionRightUp)
	} else {
		movePlayerToEdge(t, s, cfg.Tick, game.ActionLeftDown, game.ActionLeftUp)
	}

	sawBomb := false
	maxY := -1
	for i := 0; i < 2000; i++ {
		s.Step(cfg.Tick)
		if s.GameOver() {
			t.Fatalf("player at x=%d was hit while out of the firing column", s.PlayerX())
		}
		bombs := s.AlienBullets()
		if len(bombs) > cfg.MaxAlienBullets {
			t.Fatalf("alien bombs exceeded the cap: got %d, want at most %d", len(bombs), cfg.MaxAlienBullets)
		}
		for _, b := range bombs {
			sawBomb = true
			if b.Y > maxY {
				maxY = b.Y
			}
			if b.Y > cfg.Height {
				t.Fatalf("bomb was not removed after passing the field bottom: y=%d height=%d", b.Y, cfg.Height)
			}
		}
	}
	if !sawBomb {
		t.Fatal("no alien bomb was ever fired")
	}
	if maxY < cfg.Height/2 {
		t.Fatalf("bombs never travelled down the field: max y=%d", maxY)
	}
}

func TestZeroLivesEndsTheGame(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 1
	cfg.Cols = 2
	cfg.Width = 100
	cfg.Height = 60
	cfg.PlayerSpeed = 100
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Nanosecond
	cfg.AlienBulletSpeed = 200
	cfg.MaxAlienBullets = 1
	s := game.New(&seqRand{}, cfg)

	lost := loseLives(t, s, cfg, 3, 100000)
	if lost != 3 {
		t.Fatalf("lost %d lives, want 3 (lives=%d, gameOver=%v)", lost, s.Lives(), s.GameOver())
	}
	if got := s.Lives(); got != 0 {
		t.Fatalf("Lives() = %d, want 0", got)
	}
	if !s.GameOver() {
		t.Fatal("GameOver() = false after losing every life")
	}
}

func TestAliensReachingThePlayerLineEndTheGame(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 1
	cfg.Cols = 1
	cfg.Width = 20
	cfg.Height = 50
	cfg.AlienStep = 1
	cfg.AlienStepEvery = cfg.Tick // one formation step per tick
	cfg.AlienDescend = 2
	cfg.AlienFireEvery = time.Hour
	s := newState(cfg)

	over := false
	for i := 0; i < 20000; i++ {
		s.Step(cfg.Tick)
		if s.GameOver() {
			over = true
			break
		}
	}
	if !over {
		t.Fatalf("game did not end when the formation reached the player line (aliens=%v)", s.Aliens())
	}
	if got := s.Lives(); got != 3 {
		t.Fatalf("Lives() = %d, want 3: the game must end from the formation reaching the line, not from bombs", got)
	}
}
