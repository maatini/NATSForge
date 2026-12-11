package game_test

// Contract exercised by the V2 test suite
// ========================================
//
// These tests cover the gameplay additions of the V2 ticket while keeping the
// existing engine API untouched. They rely on the following additive surface of
// spaceinvaders/internal/game:
//
//	Config additions (zero value disables the feature):
//	  WaveStepFactor       float64  formation interval multiplier per wave
//	  WaveFireFactor       float64  alien fire interval multiplier per wave
//	  WaveExtraBombsPerWave int     extra simultaneous bombs per wave
//	  UFOEvery             time.Duration
//	  UFOSpeed             int      cells per second
//	  UFOBonus             int
//	  BunkerCount          int
//	  BunkerBlocksWide     int
//	  BunkerBlocksHigh     int
//	  PowerUpDropPercent   int      0..100 chance per kill
//	  PowerUpFallSpeed     int      cells per second
//	  RapidFireDuration    time.Duration
//	  RapidFireMaxBullets  int
//
//	Views:
//	  PlayerPosition() (x, y float64)
//	  PlayerBullets() []ProjectileView
//	  AlienBulletViews() []ProjectileView
//	  UFOView() (UFOState, bool)
//	  Bunkers() []Bunker
//	  PowerUps() []PowerUp
//	  FormationPhase() int
//	  RapidFireRemaining() time.Duration
//	  FormationStepInterval() time.Duration
//	  AlienFireInterval() time.Duration
//	  AlienBulletLimit() int
//
//	ProjectileView / UFOState / PowerUp carry an ID plus fractional X/Y cells.
//	Bunker carries its top-left cell, its size and a row-major slice of intact
//	cell flags (Cells). The existing integer accessors (PlayerX, PlayerBullet,
//	AlienBullets) keep their old behaviour.

import (
	"math"
	"testing"
	"time"

	"spaceinvaders/internal/game"
)

// intactCount returns how many cells of a bunker are still intact.
func intactCount(b game.Bunker) int {
	n := 0
	for _, alive := range b.Cells {
		if alive {
			n++
		}
	}
	return n
}

// bunkerCovers reports whether any intact bunker block lies within two cells
// of x, which is the tolerance used by bullet/alien collisions.
func bunkerCovers(bunkers []game.Bunker, x float64) bool {
	for _, b := range bunkers {
		for row := 0; row < b.Height; row++ {
			for col := 0; col < b.Width; col++ {
				idx := row*b.Width + col
				if idx >= len(b.Cells) || !b.Cells[idx] {
					continue
				}
				if math.Abs(float64(b.X+col)-x) <= 2 {
					return true
				}
			}
		}
	}
	return false
}

func signOf(v float64) float64 {
	if v > 0 {
		return 1
	}
	if v < 0 {
		return -1
	}
	return 0
}

// TestDefaultConfigEnablesV2Features guards the playable server tuning: the
// features must actually be enabled, and the wave factors must make each wave
// harder rather than easier.
func TestDefaultConfigEnablesV2Features(t *testing.T) {
	cfg := game.DefaultConfig()

	if cfg.UFOEvery <= 0 {
		t.Errorf("DefaultConfig().UFOEvery = %v, want > 0 so UFOs appear", cfg.UFOEvery)
	}
	if cfg.UFOSpeed <= 0 {
		t.Errorf("DefaultConfig().UFOSpeed = %d, want > 0", cfg.UFOSpeed)
	}
	if cfg.UFOBonus <= 0 {
		t.Errorf("DefaultConfig().UFOBonus = %d, want > 0", cfg.UFOBonus)
	}
	if cfg.BunkerCount < 4 {
		t.Errorf("DefaultConfig().BunkerCount = %d, want at least 4 destructible bunkers", cfg.BunkerCount)
	}
	if cfg.BunkerBlocksWide <= 0 || cfg.BunkerBlocksHigh <= 0 {
		t.Errorf("DefaultConfig() bunker size = %dx%d, want positive dimensions",
			cfg.BunkerBlocksWide, cfg.BunkerBlocksHigh)
	}
	if cfg.PowerUpDropPercent <= 0 || cfg.PowerUpDropPercent > 100 {
		t.Errorf("DefaultConfig().PowerUpDropPercent = %d, want in (0,100]", cfg.PowerUpDropPercent)
	}
	if cfg.PowerUpFallSpeed <= 0 {
		t.Errorf("DefaultConfig().PowerUpFallSpeed = %d, want > 0", cfg.PowerUpFallSpeed)
	}
	if cfg.RapidFireDuration <= 0 {
		t.Errorf("DefaultConfig().RapidFireDuration = %v, want > 0", cfg.RapidFireDuration)
	}
	if cfg.RapidFireMaxBullets < 2 {
		t.Errorf("DefaultConfig().RapidFireMaxBullets = %d, want >= 2", cfg.RapidFireMaxBullets)
	}
	if cfg.WaveStepFactor <= 0 || cfg.WaveStepFactor >= 1 {
		t.Errorf("DefaultConfig().WaveStepFactor = %v, want in (0,1) so waves speed up", cfg.WaveStepFactor)
	}
	if cfg.WaveFireFactor <= 0 || cfg.WaveFireFactor >= 1 {
		t.Errorf("DefaultConfig().WaveFireFactor = %v, want in (0,1) so waves fire more often", cfg.WaveFireFactor)
	}
	if cfg.WaveExtraBombsPerWave < 1 {
		t.Errorf("DefaultConfig().WaveExtraBombsPerWave = %d, want >= 1", cfg.WaveExtraBombsPerWave)
	}
}

// TestWaveScalingMakesLaterWavesHarder verifies the per-wave tuning: each wave
// makes the formation faster, the aliens fire more often and more bombs may be
// in flight. Wave 1 must reproduce the base tuning exactly.
func TestWaveScalingMakesLaterWavesHarder(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 1
	cfg.Cols = 2
	cfg.Width = 120
	cfg.Height = 100
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Hour
	cfg.BulletSpeed = 100
	cfg.WaveStepFactor = 0.5
	cfg.WaveFireFactor = 0.5
	cfg.WaveExtraBombsPerWave = 1

	s := newState(cfg)

	wave1Step := s.FormationStepInterval()
	wave1Fire := s.AlienFireInterval()
	wave1Bombs := s.AlienBulletLimit()

	if wave1Step != cfg.AlienStepEvery {
		t.Fatalf("wave 1 FormationStepInterval() = %v, want the base %v", wave1Step, cfg.AlienStepEvery)
	}
	if wave1Fire != cfg.AlienFireEvery {
		t.Fatalf("wave 1 AlienFireInterval() = %v, want the base %v", wave1Fire, cfg.AlienFireEvery)
	}
	if wave1Bombs != cfg.MaxAlienBullets {
		t.Fatalf("wave 1 AlienBulletLimit() = %d, want the base %d", wave1Bombs, cfg.MaxAlienBullets)
	}

	killAllAliens(t, s, cfg)
	for i := 0; i < 5000 && s.Wave() == 1; i++ {
		s.Step(cfg.Tick)
	}
	if got := s.Wave(); got != 2 {
		t.Fatalf("Wave() = %d after clearing the formation, want 2", got)
	}

	wave2Step := s.FormationStepInterval()
	wave2Fire := s.AlienFireInterval()
	wave2Bombs := s.AlienBulletLimit()

	if wave2Step <= 0 {
		t.Fatalf("wave 2 FormationStepInterval() = %v, want > 0", wave2Step)
	}
	if wave2Step >= wave1Step {
		t.Errorf("wave 2 formation interval = %v, want smaller than wave 1 (%v)", wave2Step, wave1Step)
	}
	if wave2Fire >= wave1Fire {
		t.Errorf("wave 2 alien fire interval = %v, want smaller than wave 1 (%v)", wave2Fire, wave1Fire)
	}
	if wave2Bombs <= wave1Bombs {
		t.Errorf("wave 2 simultaneous bomb limit = %d, want larger than wave 1 (%d)", wave2Bombs, wave1Bombs)
	}
}

// TestZeroConfigDisablesV2Features protects the frozen V1 tests: leaving the
// new config fields at their zero value must switch every V2 mechanic off.
func TestZeroConfigDisablesV2Features(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 3
	cfg.Cols = 3
	cfg.Width = 100
	cfg.Height = 100
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Hour
	cfg.BulletSpeed = 100
	// Every V2 field stays at its zero value.

	s := newState(cfg)

	if got := len(s.Bunkers()); got != 0 {
		t.Fatalf("len(Bunkers()) = %d with BunkerCount=0, want 0", got)
	}
	if got := len(s.PowerUps()); got != 0 {
		t.Fatalf("len(PowerUps()) = %d in a fresh zero-config game, want 0", got)
	}
	if got := s.RapidFireRemaining(); got != 0 {
		t.Fatalf("RapidFireRemaining() = %v with RapidFireDuration=0, want 0", got)
	}

	for i := 0; i < 3000; i++ {
		s.Step(cfg.Tick)
		if ufo, ok := s.UFOView(); ok {
			t.Fatalf("UFO spawned in step %d although UFOEvery=0: %+v", i, ufo)
		}
	}

	// Kills must not drop power-ups or activate rapid fire either.
	killAllAliens(t, s, cfg)
	if got := len(s.PowerUps()); got != 0 {
		t.Fatalf("len(PowerUps()) = %d after kills with PowerUpDropPercent=0, want 0", got)
	}
	if got := s.RapidFireRemaining(); got != 0 {
		t.Fatalf("RapidFireRemaining() = %v after kills with rapid fire disabled, want 0", got)
	}
}

// TestUFOAppearsCrossesAndAwardsBonus covers the bonus UFO: it spawns in the
// top band, travels horizontally, and awards UFOBonus when shot down.
func TestUFOAppearsCrossesAndAwardsBonus(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 1
	cfg.Cols = 2
	cfg.Width = 100
	cfg.Height = 100
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Hour
	cfg.PlayerSpeed = 100 // one cell per tick
	cfg.BulletSpeed = 300 // fast shots keep the aim predictable
	cfg.UFOEvery = 50 * time.Millisecond
	cfg.UFOSpeed = 1 // slow enough that aiming straight up can hit it
	cfg.UFOBonus = 150

	s := newState(cfg)

	var spawned game.UFOState
	found := false
	for i := 0; i < 2000 && !found; i++ {
		s.Step(cfg.Tick)
		if u, ok := s.UFOView(); ok {
			spawned = u
			found = true
		}
	}
	if !found {
		t.Fatalf("no UFO appeared within %v although UFOEvery=%v", 2000*cfg.Tick, cfg.UFOEvery)
	}
	if spawned.Y < 0 || spawned.Y >= float64(cfg.Height)/4 {
		t.Fatalf("UFO spawned at y=%.2f, want it in the top band of the field (height=%d)", spawned.Y, cfg.Height)
	}

	// It has to cross the top of the field horizontally.
	startX := spawned.X
	for i := 0; i < 20; i++ {
		s.Step(cfg.Tick)
	}
	moved, ok := s.UFOView()
	if !ok {
		t.Fatal("UFO disappeared without being shot")
	}
	if math.Abs(moved.X-startX) < 0.05 {
		t.Fatalf("UFO did not move horizontally: x %.3f -> %.3f", startX, moved.X)
	}

	// Steer under the UFO and shoot it down. Only fire while the ship is clear
	// of the alien columns so the score delta can only come from the UFO.
	alienXs := make([]float64, 0, len(s.Aliens()))
	for _, a := range s.Aliens() {
		alienXs = append(alienXs, float64(a.X))
	}

	before := s.Score()
	fired := false
	prevX := moved.X
	dir := 0.0
	for i := 0; i < 20000; i++ {
		ufo, active := s.UFOView()
		if !active {
			break
		}
		if ufo.X != prevX {
			dir = signOf(ufo.X - prevX)
			prevX = ufo.X
		}

		// Aim where the UFO will be once a bullet fired now reaches its row.
		flight := float64(s.PlayerY()-int(ufo.Y)) / float64(cfg.BulletSpeed)
		predicted := ufo.X + dir*float64(cfg.UFOSpeed)*flight

		px, _ := s.PlayerPosition()
		// Bullets are spawned at the rounded ship cell, so compare that cell
		// with the predicted UFO centre instead of the fractional position.
		shotX := math.Round(px)
		clear := true
		for _, ax := range alienXs {
			if math.Abs(shotX-ax) <= 2.5 {
				clear = false
				break
			}
		}

		s.Apply(game.ActionLeftUp)
		s.Apply(game.ActionRightUp)

		switch {
		case math.Abs(shotX-predicted) <= 1:
			if clear && len(s.PlayerBullets()) == 0 {
				s.Apply(game.ActionShoot)
				fired = true
			}
		case shotX < predicted:
			s.Apply(game.ActionRightDown)
		default:
			s.Apply(game.ActionLeftDown)
		}
		s.Step(cfg.Tick)
	}
	s.Apply(game.ActionLeftUp)
	s.Apply(game.ActionRightUp)

	if !fired {
		t.Fatal("never got a clear shot at the UFO")
	}
	if _, active := s.UFOView(); active {
		t.Fatal("UFO is still active after the shooting loop")
	}
	if gained := s.Score() - before; gained < cfg.UFOBonus {
		t.Fatalf("shooting down the UFO awarded %d points, want at least UFOBonus=%d", gained, cfg.UFOBonus)
	}
}

// TestBunkersAreDestructibleFromBothSides verifies that destroyable bunkers
// stop and consume player bullets from below and alien bombs from above.
func TestBunkersAreDestructibleFromBothSides(t *testing.T) {
	t.Run("player shot destroys blocks and is consumed", func(t *testing.T) {
		cfg := testConfig()
		cfg.Rows = 1
		cfg.Cols = 1
		cfg.Width = 100
		cfg.Height = 100
		cfg.AlienStepEvery = time.Hour
		cfg.AlienFireEvery = time.Hour
		cfg.BulletSpeed = 100
		cfg.BunkerCount = 1
		cfg.BunkerBlocksWide = 4
		cfg.BunkerBlocksHigh = 3
		s := newState(cfg)

		bunkers := s.Bunkers()
		if len(bunkers) != 1 {
			t.Fatalf("len(Bunkers()) = %d with BunkerCount=1, want 1", len(bunkers))
		}
		bunker := bunkers[0]
		if bunker.Width != cfg.BunkerBlocksWide || bunker.Height != cfg.BunkerBlocksHigh {
			t.Fatalf("bunker size = %dx%d, want %dx%d",
				bunker.Width, bunker.Height, cfg.BunkerBlocksWide, cfg.BunkerBlocksHigh)
		}
		if len(bunker.Cells) != bunker.Width*bunker.Height {
			t.Fatalf("len(Cells) = %d, want %d", len(bunker.Cells), bunker.Width*bunker.Height)
		}
		before := intactCount(bunker)
		if before != bunker.Width*bunker.Height {
			t.Fatalf("fresh bunker has %d intact cells, want all %d", before, bunker.Width*bunker.Height)
		}

		movePlayerTo(t, s, cfg.Tick, bunker.X+bunker.Width/2)
		s.Apply(game.ActionShoot)

		after := before
		for i := 0; i < 500 && after == before; i++ {
			s.Step(cfg.Tick)
			after = intactCount(s.Bunkers()[0])
		}
		if after >= before {
			t.Fatalf("player shot did not destroy any bunker block: intact %d -> %d", before, after)
		}
		if got := len(s.PlayerBullets()); got != 0 {
			t.Fatalf("len(PlayerBullets()) = %d after the bunker absorbed the shot, want 0", got)
		}
	})

	t.Run("alien bomb destroys blocks and is consumed", func(t *testing.T) {
		cfg := testConfig()
		cfg.Rows = 1
		cfg.Cols = 1
		cfg.Width = 100
		cfg.Height = 100
		cfg.PlayerSpeed = 1000 // leave the firing column quickly
		cfg.AlienStepEvery = time.Hour
		cfg.AlienFireEvery = time.Nanosecond
		cfg.AlienBulletSpeed = 50
		cfg.MaxAlienBullets = 1
		cfg.BunkerCount = 1
		cfg.BunkerBlocksWide = 4
		cfg.BunkerBlocksHigh = 3
		s := game.New(&seqRand{}, cfg)

		bunker := s.Bunkers()[0]
		before := intactCount(bunker)

		// Steer the ship away so a bomb can only be stopped by the bunker.
		movePlayerToEdge(t, s, cfg.Tick, game.ActionRightDown, game.ActionRightUp)

		maxBombY := -1.0
		after := before
		for i := 0; i < 2000 && after == before; i++ {
			s.Step(cfg.Tick)
			for _, b := range s.AlienBulletViews() {
				if b.Y > maxBombY {
					maxBombY = b.Y
				}
			}
			after = intactCount(s.Bunkers()[0])
		}
		if after >= before {
			t.Fatalf("alien bomb did not destroy any bunker block: intact %d -> %d", before, after)
		}
		if maxBombY < 0 {
			t.Fatal("no alien bomb was ever observed")
		}
		// The bomb must be consumed at the bunker instead of falling through
		// to the ship.
		if limit := float64(bunker.Y) + 1; maxBombY > limit {
			t.Fatalf("alien bomb passed through the bunker: reached y=%.2f, bunker top is y=%d", maxBombY, bunker.Y)
		}
	})
}

// TestPowerUpDropsGrantsRapidFireAndExpires covers the falling power-up:
// a kill drops it, collecting it grants a temporarily higher bullet cap and
// adds no score, and after RapidFireDuration the cap returns to one.
func TestPowerUpDropsGrantsRapidFireAndExpires(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 1
	cfg.Cols = 2
	cfg.Width = 100
	cfg.Height = 100
	cfg.AlienStepEvery = time.Hour
	cfg.AlienFireEvery = time.Hour
	cfg.BulletSpeed = 100
	cfg.PowerUpDropPercent = 100
	cfg.PowerUpFallSpeed = 100
	cfg.RapidFireDuration = 500 * time.Millisecond
	cfg.RapidFireMaxBullets = 3

	s := newState(cfg)

	// Kill the left alien; the drop chance is guaranteed by 100 percent.
	target, ok := bottomAlienInColumn(s, 0)
	if !ok {
		t.Fatal("no alien in column 0")
	}
	movePlayerTo(t, s, cfg.Tick, target.X)
	fireOnce(t, s, cfg.Tick, 5000)

	drops := s.PowerUps()
	if len(drops) != 1 {
		t.Fatalf("len(PowerUps()) = %d after a kill with PowerUpDropPercent=100, want 1", len(drops))
	}
	fallStart := drops[0].Y
	for i := 0; i < 5; i++ {
		s.Step(cfg.Tick)
	}
	drops = s.PowerUps()
	if len(drops) != 1 {
		t.Fatalf("power-up disappeared before being collected (len=%d)", len(drops))
	}
	if drops[0].Y <= fallStart {
		t.Fatalf("power-up did not fall: y %.2f -> %.2f", fallStart, drops[0].Y)
	}

	scoreBeforePickup := s.Score()
	movePlayerTo(t, s, cfg.Tick, int(math.Round(drops[0].X)))
	for i := 0; i < 500 && s.RapidFireRemaining() <= 0; i++ {
		s.Step(cfg.Tick)
	}
	if got := s.RapidFireRemaining(); got <= 0 {
		t.Fatalf("RapidFireRemaining() = %v after collecting the power-up, want > 0", got)
	}
	if got := len(s.PowerUps()); got != 0 {
		t.Fatalf("len(PowerUps()) = %d after collecting, want 0", got)
	}
	if got := s.Score(); got != scoreBeforePickup {
		t.Fatalf("collecting the power-up changed the score: %d -> %d, want no bonus", scoreBeforePickup, got)
	}

	// Rapid fire allows more than one bullet in flight.
	s.Apply(game.ActionShoot)
	s.Step(cfg.Tick)
	s.Apply(game.ActionShoot)
	s.Step(cfg.Tick)
	if got := len(s.PlayerBullets()); got != 2 {
		t.Fatalf("len(PlayerBullets()) = %d while rapid fire is active, want 2", got)
	}

	// Let the effect (and the bullets) run out.
	for i := 0; i < 200 && s.RapidFireRemaining() > 0; i++ {
		s.Step(cfg.Tick)
	}
	if got := s.RapidFireRemaining(); got != 0 {
		t.Fatalf("RapidFireRemaining() = %v after the duration elapsed, want 0", got)
	}
	for i := 0; i < 200 && len(s.PlayerBullets()) > 0; i++ {
		s.Step(cfg.Tick)
	}
	if got := len(s.PlayerBullets()); got != 0 {
		t.Fatalf("len(PlayerBullets()) = %d before checking the normal cap, want 0", got)
	}

	// The normal single-bullet cap applies again.
	s.Apply(game.ActionShoot)
	s.Step(cfg.Tick)
	s.Apply(game.ActionShoot)
	s.Step(cfg.Tick)
	if got := len(s.PlayerBullets()); got != 1 {
		t.Fatalf("len(PlayerBullets()) = %d after rapid fire expired, want the normal cap of 1", got)
	}
}

// TestRestartClearsAllV2TransientState exercises a game in which every V2
// feature is active or damaged and verifies that ActionRestart restores a
// pristine game, including intact bunkers and a zeroed formation phase.
func TestRestartClearsAllV2TransientState(t *testing.T) {
	cfg := testConfig()
	cfg.Rows = 1
	cfg.Cols = 3
	cfg.Width = 300
	cfg.Height = 100
	cfg.PlayerSpeed = 100
	cfg.BulletSpeed = 100
	cfg.AlienStepEvery = 5 * time.Second // phase advances exactly once
	cfg.AlienFireEvery = time.Hour
	cfg.BunkerCount = 1
	cfg.BunkerBlocksWide = 4
	cfg.BunkerBlocksHigh = 3
	cfg.PowerUpDropPercent = 100
	cfg.PowerUpFallSpeed = 100
	cfg.RapidFireDuration = 5 * time.Second
	cfg.RapidFireMaxBullets = 3
	cfg.UFOEvery = 200 * time.Millisecond
	cfg.UFOSpeed = 1
	cfg.UFOBonus = 150

	s := newState(cfg)

	// Let the formation take one step so FormationPhase becomes non-zero.
	for i := 0; i < 2000 && s.FormationPhase() == 0; i++ {
		s.Step(cfg.Tick)
	}
	if got := s.FormationPhase(); got == 0 {
		t.Fatal("FormationPhase() stayed 0 although the formation stepped")
	}
	phaseBeforeRestart := s.FormationPhase()

	if _, ok := s.UFOView(); !ok {
		for i := 0; i < 2000; i++ {
			s.Step(cfg.Tick)
			if _, ok := s.UFOView(); ok {
				break
			}
		}
	}
	if _, ok := s.UFOView(); !ok {
		t.Fatalf("no UFO appeared within the configured UFOEvery=%v", cfg.UFOEvery)
	}

	// Kill an alien that is not shielded by the bunker to drop a power-up.
	var victim game.Alien
	found := false
	for _, a := range s.Aliens() {
		if !bunkerCovers(s.Bunkers(), float64(a.X)) {
			victim = a
			found = true
			break
		}
	}
	if !found {
		t.Fatal("no alien column is clear of the bunker")
	}
	movePlayerTo(t, s, cfg.Tick, victim.X)
	fireOnce(t, s, cfg.Tick, 5000)
	if got := len(s.PowerUps()); got == 0 {
		t.Fatalf("no power-up dropped after the kill (PowerUpDropPercent=100)")
	}
	for i := 0; i < 500 && s.RapidFireRemaining() <= 0; i++ {
		s.Step(cfg.Tick)
	}
	if got := s.RapidFireRemaining(); got <= 0 {
		t.Fatalf("RapidFireRemaining() = %v after collecting the drop, want > 0", got)
	}

	// Damage the bunker with a player shot fired from below.
	bunker := s.Bunkers()[0]
	intactBefore := intactCount(bunker)
	movePlayerTo(t, s, cfg.Tick, bunker.X+bunker.Width/2)
	s.Apply(game.ActionShoot)
	for i := 0; i < 500 && intactCount(s.Bunkers()[0]) == intactBefore; i++ {
		s.Step(cfg.Tick)
	}
	if got := intactCount(s.Bunkers()[0]); got >= intactBefore {
		t.Fatalf("bunker was not damaged before the restart: intact %d -> %d", intactBefore, got)
	}

	// Preconditions for a meaningful restart assertion.
	if s.Score() <= 0 {
		t.Fatalf("Score() = %d before restart, want > 0", s.Score())
	}
	if got := s.FormationPhase(); got != phaseBeforeRestart {
		t.Fatalf("FormationPhase() changed unexpectedly: %d -> %d", phaseBeforeRestart, got)
	}

	s.Apply(game.ActionRestart)
	s.Step(cfg.Tick)

	if got := s.Score(); got != 0 {
		t.Errorf("Score() = %d after restart, want 0", got)
	}
	if got := s.Lives(); got != 3 {
		t.Errorf("Lives() = %d after restart, want 3", got)
	}
	if got := s.Wave(); got != 1 {
		t.Errorf("Wave() = %d after restart, want 1", got)
	}
	if s.GameOver() {
		t.Error("GameOver() = true after restart")
	}
	if got := s.FormationPhase(); got != 0 {
		t.Errorf("FormationPhase() = %d after restart, want 0", got)
	}
	if got := len(s.PowerUps()); got != 0 {
		t.Errorf("len(PowerUps()) = %d after restart, want 0", got)
	}
	if got := s.RapidFireRemaining(); got != 0 {
		t.Errorf("RapidFireRemaining() = %v after restart, want 0", got)
	}
	if _, ok := s.UFOView(); ok {
		t.Error("UFOView() still reports a UFO after restart")
	}

	bunkers := s.Bunkers()
	if len(bunkers) != cfg.BunkerCount {
		t.Fatalf("len(Bunkers()) = %d after restart, want %d", len(bunkers), cfg.BunkerCount)
	}
	for _, b := range bunkers {
		if got, want := len(b.Cells), b.Width*b.Height; got != want {
			t.Fatalf("restarted bunker has %d cells, want %d", got, want)
		}
		if got := intactCount(b); got != b.Width*b.Height {
			t.Errorf("restarted bunker has %d/%d intact cells, want all intact", got, b.Width*b.Height)
		}
	}

	if got, want := len(s.Aliens()), cfg.Rows*cfg.Cols; got != want {
		t.Errorf("len(Aliens()) = %d after restart, want %d", got, want)
	}
	if got := len(s.PlayerBullets()); got != 0 {
		t.Errorf("len(PlayerBullets()) = %d after restart, want 0", got)
	}
	if got := len(s.AlienBulletViews()); got != 0 {
		t.Errorf("len(AlienBulletViews()) = %d after restart, want 0", got)
	}
}
