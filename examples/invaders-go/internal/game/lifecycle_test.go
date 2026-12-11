package game_test

import (
	"testing"
	"time"

	"spaceinvaders/internal/game"
)

// killAllAliens shoots down every living alien. The formation must be
// stationary for this helper (AlienStepEvery set to a very large value).
func killAllAliens(t *testing.T, s *game.State, cfg game.Config) {
	t.Helper()
	for shots := 0; len(s.Aliens()) > 0; shots++ {
		if shots > 200 {
			t.Fatalf("could not clear the formation; %d aliens still alive", len(s.Aliens()))
		}
		first := s.Aliens()[0]
		target, ok := bottomAlienInColumn(s, first.Col)
		if !ok {
			t.Fatalf("column %d has no living alien", first.Col)
		}
		movePlayerTo(t, s, cfg.Tick, target.X)
		fireOnce(t, s, cfg.Tick, 5000)
	}
}

func TestClearingAWaveAdvancesItWithAFreshFormation(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 2
	cfg.Cols = 2
	cfg.Width = 120
	cfg.Height = 100
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Hour
	cfg.BulletSpeed = 100 // one cell per Tick
	s := newState(cfg)

	killAllAliens(t, s, cfg)
	if alive := len(s.Aliens()); alive != 0 {
		t.Fatalf("len(Aliens()) = %d after clearing, want 0", alive)
	}
	clearedScore := s.Score()
	if clearedScore <= 0 {
		t.Fatalf("Score() = %d after clearing a wave, want > 0", clearedScore)
	}

	for i := 0; i < 2000 && s.Wave() == 1; i++ {
		s.Step(cfg.Tick)
	}
	if got := s.Wave(); got != 2 {
		t.Fatalf("Wave() = %d after clearing the formation, want 2", got)
	}
	if got, want := len(s.Aliens()), cfg.Rows*cfg.Cols; got != want {
		t.Fatalf("fresh wave has %d aliens, want %d", got, want)
	}
	if got := s.Score(); got != clearedScore {
		t.Fatalf("Score() = %d after a new wave, want the preserved score %d", got, clearedScore)
	}
	if s.GameOver() {
		t.Fatal("GameOver() = true after starting a new wave")
	}
}

func TestRestartResetsTheGame(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 2
	cfg.Cols = 1
	cfg.Width = 100
	cfg.Height = 100
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Hour
	cfg.BulletSpeed = 100
	s := newState(cfg)

	target, ok := bottomAlienInColumn(s, 0)
	if !ok {
		t.Fatal("no alien in column 0")
	}
	movePlayerTo(t, s, cfg.Tick, target.X)
	fireOnce(t, s, cfg.Tick, 5000)
	if s.Score() <= 0 {
		t.Fatalf("Score() = %d, want > 0 before restarting", s.Score())
	}

	s.Apply(game.ActionRestart)
	s.Step(cfg.Tick)

	if got := s.Score(); got != 0 {
		t.Fatalf("Score() = %d after restart, want 0", got)
	}
	if got := s.Lives(); got != 3 {
		t.Fatalf("Lives() = %d after restart, want 3", got)
	}
	if got := s.Wave(); got != 1 {
		t.Fatalf("Wave() = %d after restart, want 1", got)
	}
	if s.GameOver() {
		t.Fatal("GameOver() = true after restart")
	}
	if got, want := len(s.Aliens()), cfg.Rows*cfg.Cols; got != want {
		t.Fatalf("len(Aliens()) = %d after restart, want %d", got, want)
	}
	if got, want := s.PlayerX(), cfg.Width/2; got != want {
		t.Fatalf("PlayerX() = %d after restart, want %d", got, want)
	}
	if _, ok := s.PlayerBullet(); ok {
		t.Fatal("PlayerBullet() reported a bullet after restart")
	}
	if got := len(s.AlienBullets()); got != 0 {
		t.Fatalf("len(AlienBullets()) = %d after restart, want 0", got)
	}
}

func TestRestartAfterGameOver(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 1
	cfg.Cols = 1
	cfg.Width = 20
	cfg.Height = 50
	cfg.AlienStep = 1
	cfg.AlienStepEvery = cfg.Tick
	cfg.AlienDescend = 2
	cfg.AlienFireEvery = time.Hour
	s := newState(cfg)

	for i := 0; i < 20000 && !s.GameOver(); i++ {
		s.Step(cfg.Tick)
	}
	if !s.GameOver() {
		t.Fatal("game did not reach the game-over state")
	}

	s.Apply(game.ActionRestart)
	s.Step(cfg.Tick)

	if s.GameOver() {
		t.Fatal("GameOver() = true after restarting")
	}
	if got := s.Lives(); got != 3 {
		t.Fatalf("Lives() = %d after restart, want 3", got)
	}
	if got := s.Wave(); got != 1 {
		t.Fatalf("Wave() = %d after restart, want 1", got)
	}
	if got, want := len(s.Aliens()), cfg.Rows*cfg.Cols; got != want {
		t.Fatalf("len(Aliens()) = %d after restart, want %d", got, want)
	}
}
