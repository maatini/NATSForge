// Package game implements the pure Space Invaders simulation. It performs no
// I/O, starts no goroutines and never reads a clock: callers inject the
// randomness and pass an explicit time delta to Step.
package game

import (
	"math"
	"time"
)

// Rand is the randomness source used for alien fire selection, UFO spawns and
// power-up drops.
type Rand interface {
	Intn(n int) int
}

// Action is a player intent. Movement actions come in down/up pairs so that
// holding a key moves the ship until the matching release action arrives.
type Action int

const (
	ActionLeftDown Action = iota
	ActionLeftUp
	ActionRightDown
	ActionRightUp
	ActionShoot
	ActionRestart
)

// Config describes the playfield and the tuning of the simulation.
type Config struct {
	Width, Height int
	Rows, Cols    int
	Tick          time.Duration

	PlayerSpeed      int // cells per second while a direction is held
	BulletSpeed      int // player bullet cells per second, upwards
	AlienBulletSpeed int // alien bomb cells per second, downwards

	AlienStep       int           // horizontal cells per formation step
	AlienStepEvery  time.Duration // interval for a full formation
	AlienDescend    int           // cells dropped when the formation reverses
	AlienFireEvery  time.Duration // base interval between alien shots
	MaxAlienBullets int

	// The fields below are the V2 additions. Their zero value disables the
	// feature, so callers that do not opt in keep the original behaviour.
	WaveStepFactor        float64       // formation interval multiplier per wave (<=0 means 1)
	WaveFireFactor        float64       // alien fire interval multiplier per wave (<=0 means 1)
	WaveExtraBombsPerWave int           // extra simultaneous alien bombs per wave
	UFOEvery              time.Duration // interval between bonus UFOs (<=0 disables)
	UFOSpeed              int           // UFO cells per second
	UFOBonus              int           // score awarded for shooting the UFO
	BunkerCount           int           // number of destructible bunkers (<=0 disables)
	BunkerBlocksWide      int           // bunker width in cells
	BunkerBlocksHigh      int           // bunker height in cells
	PowerUpDropPercent    int           // chance in percent that a kill drops a power-up
	PowerUpFallSpeed      int           // power-up cells per second, downwards
	RapidFireDuration     time.Duration // how long a collected power-up lasts
	RapidFireMaxBullets   int           // simultaneous player bullets during rapid fire
}

// Alien is a living invader. X and Y are playfield cells; Y grows downwards.
type Alien struct {
	Row, Col int
	X, Y     int
}

// Bullet is a projectile position in playfield cells.
type Bullet struct {
	X, Y int
}

// ProjectileView is a projectile with a stable ID and fractional position, so
// clients can interpolate it between snapshots.
type ProjectileView struct {
	ID int
	X  float64
	Y  float64
}

// UFOState is the bonus UFO with a stable ID and fractional position.
type UFOState struct {
	ID int
	X  float64
	Y  float64
}

// PowerUp is a falling rapid-fire pickup.
type PowerUp struct {
	ID int
	X  float64
	Y  float64
}

// Bunker is one destructible shield. X and Y are the top-left playfield cell;
// Cells is a row-major grid of intact blocks (true means still standing).
type Bunker struct {
	X, Y          int
	Width, Height int
	Cells         []bool
}

const (
	startingLives   = 3
	playerRowOffset = 3 // the ship sits this many cells above the bottom
	alienSpacing    = 5 // horizontal distance between formation columns
	alienRowsGap    = 3 // vertical distance between formation rows
	formationTop    = 3 // Y of the top row of a fresh formation
	alienHitRadius  = 2 // horizontal tolerance for bullet collisions
	playerHitRadius = 2 // horizontal tolerance for bomb collisions
	waveSpawnDelay  = 500 * time.Millisecond

	waveStepFloor      = 80 * time.Millisecond
	waveFireFloor      = 120 * time.Millisecond
	alienBulletCap     = 9
	bunkerRowOffset    = 8 // rows between the ship and the bunker top
	ufoTopRow          = 2 // Y of the UFO
	ufoHitRadius       = 2 // horizontal tolerance for shooting the UFO
	maxPowerUpDropRate = 100
)

type projectile struct {
	id int
	x  float64
	y  float64
}

type ufo struct {
	id  int
	x   float64
	y   float64
	dir int
}

type powerUp struct {
	id int
	x  float64
	y  float64
}

type bunker struct {
	x, y          int
	width, height int
	cells         []bool
}

// State is one running game.
type State struct {
	rnd Rand
	cfg Config

	aliens      []Alien
	totalAliens int

	playerX float64
	playerY int

	leftHeld  bool
	rightHeld bool

	shootPending   bool
	restartPending bool

	playerBullets []projectile
	alienBullets  []projectile

	ufo      *ufo
	ufoTimer time.Duration

	bunkers            []bunker
	powerUps           []powerUp
	rapidFireRemaining time.Duration

	formationPhase int

	score    int
	lives    int
	wave     int
	gameOver bool

	direction int
	stepTimer time.Duration
	fireTimer time.Duration
	waveTimer time.Duration

	nextID int
}

// DefaultConfig returns the configuration used by the playable server.
func DefaultConfig() Config {
	return Config{
		Width:            64,
		Height:           40,
		Rows:             5,
		Cols:             11,
		Tick:             50 * time.Millisecond,
		PlayerSpeed:      30,
		BulletSpeed:      60,
		AlienBulletSpeed: 20,
		AlienStep:        1,
		AlienStepEvery:   600 * time.Millisecond,
		AlienDescend:     2,
		AlienFireEvery:   900 * time.Millisecond,
		MaxAlienBullets:  3,

		WaveStepFactor:        0.88,
		WaveFireFactor:        0.90,
		WaveExtraBombsPerWave: 1,
		UFOEvery:              12 * time.Second,
		UFOSpeed:              20,
		UFOBonus:              150,
		BunkerCount:           4,
		BunkerBlocksWide:      6,
		BunkerBlocksHigh:      3,
		PowerUpDropPercent:    15,
		PowerUpFallSpeed:      8,
		RapidFireDuration:     8 * time.Second,
		RapidFireMaxBullets:   3,
	}
}

// New creates a game in its initial state.
func New(rnd Rand, cfg Config) *State {
	if rnd == nil {
		rnd = fixedRand{}
	}
	s := &State{rnd: rnd, cfg: withDefaults(cfg)}
	s.reset()
	return s
}

// withDefaults fills in values that are zero or negative so the server can
// call New with a partially specified Config. The V2 fields are deliberately
// left untouched: their zero value means "disabled".
func withDefaults(c Config) Config {
	if c.Width <= 0 {
		c.Width = 64
	}
	if c.Height <= 0 {
		c.Height = 40
	}
	if c.Rows <= 0 {
		c.Rows = 5
	}
	if c.Cols <= 0 {
		c.Cols = 11
	}
	if c.Tick <= 0 {
		c.Tick = 50 * time.Millisecond
	}
	if c.PlayerSpeed <= 0 {
		c.PlayerSpeed = 30
	}
	if c.BulletSpeed <= 0 {
		c.BulletSpeed = 60
	}
	if c.AlienBulletSpeed <= 0 {
		c.AlienBulletSpeed = 20
	}
	if c.AlienStep <= 0 {
		c.AlienStep = 1
	}
	if c.AlienStepEvery <= 0 {
		c.AlienStepEvery = 600 * time.Millisecond
	}
	if c.AlienDescend <= 0 {
		c.AlienDescend = 2
	}
	if c.AlienFireEvery <= 0 {
		c.AlienFireEvery = 900 * time.Millisecond
	}
	if c.MaxAlienBullets <= 0 {
		c.MaxAlienBullets = 3
	}
	return c
}

func (s *State) reset() {
	s.score = 0
	s.lives = startingLives
	s.wave = 1
	s.gameOver = false

	s.playerX = float64(s.cfg.Width / 2)
	s.playerY = s.cfg.Height - playerRowOffset

	s.leftHeld = false
	s.rightHeld = false
	s.shootPending = false
	s.restartPending = false
	s.playerBullets = nil
	s.alienBullets = nil
	s.ufo = nil
	s.ufoTimer = 0
	s.powerUps = nil
	s.rapidFireRemaining = 0
	s.formationPhase = 0

	s.stepTimer = 0
	s.fireTimer = 0
	s.waveTimer = 0
	s.direction = 1

	s.spawnFormation()
}

func (s *State) spawnFormation() {
	totalWidth := (s.cfg.Cols - 1) * alienSpacing
	startX := (s.cfg.Width - totalWidth) / 2
	if startX < 1 {
		startX = 1
	}

	s.aliens = make([]Alien, 0, s.cfg.Rows*s.cfg.Cols)
	for row := 0; row < s.cfg.Rows; row++ {
		for col := 0; col < s.cfg.Cols; col++ {
			s.aliens = append(s.aliens, Alien{
				Row: row,
				Col: col,
				X:   startX + col*alienSpacing,
				Y:   formationTop + row*alienRowsGap,
			})
		}
	}
	s.totalAliens = len(s.aliens)
	s.direction = 1
	s.stepTimer = 0
	s.fireTimer = 0
	s.waveTimer = 0

	// A fresh wave (or a restart) starts without transient V2 state.
	s.ufo = nil
	s.ufoTimer = 0
	s.powerUps = nil
	s.rapidFireRemaining = 0

	s.spawnBunkers()
}

// spawnBunkers builds the destructible shields above the ship. The whole code
// path is inert when BunkerCount is zero, which keeps the V1 tests unchanged.
func (s *State) spawnBunkers() {
	if s.cfg.BunkerCount <= 0 || s.cfg.BunkerBlocksWide <= 0 || s.cfg.BunkerBlocksHigh <= 0 {
		s.bunkers = nil
		return
	}

	width := s.cfg.BunkerBlocksWide
	height := s.cfg.BunkerBlocksHigh
	gap := (s.cfg.Width - s.cfg.BunkerCount*width) / (s.cfg.BunkerCount + 1)
	if gap < 0 {
		gap = 0
	}
	y := s.playerY - bunkerRowOffset
	if y < 0 {
		y = 0
	}

	s.bunkers = make([]bunker, 0, s.cfg.BunkerCount)
	for i := 0; i < s.cfg.BunkerCount; i++ {
		x := gap + i*(width+gap)
		if maxX := s.cfg.Width - width; x > maxX {
			x = maxX
		}
		if x < 0 {
			x = 0
		}
		cells := make([]bool, width*height)
		for j := range cells {
			cells[j] = true
		}
		s.bunkers = append(s.bunkers, bunker{x: x, y: y, width: width, height: height, cells: cells})
	}
}

// Apply records a player action. Movement actions are held until released.
func (s *State) Apply(a Action) {
	switch a {
	case ActionLeftDown:
		s.leftHeld = true
	case ActionLeftUp:
		s.leftHeld = false
	case ActionRightDown:
		s.rightHeld = true
	case ActionRightUp:
		s.rightHeld = false
	case ActionShoot:
		s.shootPending = true
	case ActionRestart:
		s.restartPending = true
	}
}

// Step advances the simulation by dt.
func (s *State) Step(dt time.Duration) {
	if dt <= 0 {
		return
	}
	if s.restartPending {
		s.restartPending = false
		s.reset()
	}
	if s.gameOver {
		return
	}

	s.movePlayer(dt)
	s.firePlayerBullet()
	s.updateFormation(dt)
	s.updateAlienFire(dt)
	s.updatePlayerBullets(dt)
	s.updateAlienBullets(dt)
	s.updateUFO(dt)
	s.updatePowerUps(dt)
	s.updateRapidFire(dt)
	s.updateGameState(dt)
}

func (s *State) movePlayer(dt time.Duration) {
	direction := 0
	if s.leftHeld {
		direction--
	}
	if s.rightHeld {
		direction++
	}
	if direction == 0 {
		return
	}

	s.playerX += float64(direction) * float64(s.cfg.PlayerSpeed) * dt.Seconds()
	if s.playerX < 0 {
		s.playerX = 0
	}
	maxX := float64(s.cfg.Width - 1)
	if s.playerX > maxX {
		s.playerX = maxX
	}
}

func (s *State) firePlayerBullet() {
	if !s.shootPending {
		return
	}
	s.shootPending = false

	limit := 1
	if s.rapidFireRemaining > 0 && s.cfg.RapidFireMaxBullets > 1 {
		limit = s.cfg.RapidFireMaxBullets
	}
	if len(s.playerBullets) >= limit {
		return
	}

	s.playerBullets = append(s.playerBullets, projectile{
		id: s.newID(),
		x:  float64(s.PlayerX()),
		y:  float64(s.playerY - 1),
	})
}

func (s *State) updateFormation(dt time.Duration) {
	if len(s.aliens) == 0 {
		return
	}

	interval := s.formationInterval()
	s.stepTimer += dt
	if s.stepTimer < interval {
		return
	}
	s.stepTimer = 0
	s.moveFormation()
}

// FormationStepInterval reports the wave-scaled base interval of a formation
// step, before the living-alien speed-up is applied.
func (s *State) FormationStepInterval() time.Duration {
	factor := s.cfg.WaveStepFactor
	if factor <= 0 {
		factor = 1
	}
	interval := time.Duration(float64(s.cfg.AlienStepEvery) * math.Pow(factor, float64(s.wave-1)))
	if s.wave > 1 && interval < waveStepFloor {
		interval = waveStepFloor
	}
	if interval < time.Millisecond {
		interval = time.Millisecond
	}
	return interval
}

func (s *State) formationInterval() time.Duration {
	base := s.FormationStepInterval()
	if s.totalAliens <= 0 {
		return base
	}
	interval := time.Duration(float64(base) * float64(len(s.aliens)) / float64(s.totalAliens))
	if interval < time.Millisecond {
		interval = time.Millisecond
	}
	return interval
}

func (s *State) moveFormation() {
	s.formationPhase++

	minX, maxX := s.formationBounds()
	step := s.cfg.AlienStep

	if s.direction > 0 && maxX+step > s.cfg.Width-1 {
		s.reverseFormation()
		return
	}
	if s.direction < 0 && minX-step < 0 {
		s.reverseFormation()
		return
	}

	for i := range s.aliens {
		s.aliens[i].X += s.direction * step
	}
}

func (s *State) reverseFormation() {
	s.direction = -s.direction
	for i := range s.aliens {
		s.aliens[i].Y += s.cfg.AlienDescend
	}
}

func (s *State) formationBounds() (minX, maxX int) {
	minX = s.aliens[0].X
	maxX = s.aliens[0].X
	for _, a := range s.aliens[1:] {
		if a.X < minX {
			minX = a.X
		}
		if a.X > maxX {
			maxX = a.X
		}
	}
	return minX, maxX
}

// AlienFireInterval reports the wave-scaled interval between alien shots.
func (s *State) AlienFireInterval() time.Duration {
	factor := s.cfg.WaveFireFactor
	if factor <= 0 {
		factor = 1
	}
	interval := time.Duration(float64(s.cfg.AlienFireEvery) * math.Pow(factor, float64(s.wave-1)))
	if s.wave > 1 && interval < waveFireFloor {
		interval = waveFireFloor
	}
	if interval < time.Millisecond {
		interval = time.Millisecond
	}
	return interval
}

// AlienBulletLimit reports how many alien bombs may be in flight at once.
func (s *State) AlienBulletLimit() int {
	limit := s.cfg.MaxAlienBullets
	if s.cfg.WaveExtraBombsPerWave > 0 && s.wave > 1 {
		limit += (s.wave - 1) * s.cfg.WaveExtraBombsPerWave
	}
	if limit > alienBulletCap {
		limit = alienBulletCap
	}
	if limit < 1 {
		limit = 1
	}
	return limit
}

func (s *State) updateAlienFire(dt time.Duration) {
	if len(s.aliens) == 0 {
		return
	}

	s.fireTimer += dt
	if s.fireTimer < s.AlienFireInterval() {
		return
	}
	s.fireTimer = 0
	if len(s.alienBullets) >= s.AlienBulletLimit() {
		return
	}

	shooters := s.frontLine()
	if len(shooters) == 0 {
		return
	}
	shooter := shooters[s.rnd.Intn(len(shooters))]
	s.alienBullets = append(s.alienBullets, projectile{
		id: s.newID(),
		x:  float64(shooter.X),
		y:  float64(shooter.Y + 1),
	})
}

// frontLine returns the lowest living alien of every column. Only these
// aliens are allowed to fire.
func (s *State) frontLine() []Alien {
	shooters := make([]Alien, 0, s.cfg.Cols)
	for col := 0; col < s.cfg.Cols; col++ {
		var lowest Alien
		found := false
		for _, a := range s.aliens {
			if a.Col != col {
				continue
			}
			if !found || a.Y > lowest.Y {
				lowest = a
				found = true
			}
		}
		if found {
			shooters = append(shooters, lowest)
		}
	}
	return shooters
}

func (s *State) updatePlayerBullets(dt time.Duration) {
	if len(s.playerBullets) == 0 {
		return
	}

	speed := float64(s.cfg.BulletSpeed) * dt.Seconds()
	remaining := s.playerBullets[:0]
	for _, b := range s.playerBullets {
		prevY := b.y
		b.y -= speed

		if s.hitBunker(b.x, b.y, prevY, true) {
			continue
		}
		if s.collidePlayerBullet(&b, prevY) {
			continue
		}
		if b.y >= 0 {
			remaining = append(remaining, b)
		}
	}
	s.playerBullets = remaining
}

// collidePlayerBullet resolves a hit against aliens first and the bonus UFO
// second. It reports whether the bullet was consumed.
func (s *State) collidePlayerBullet(b *projectile, prevY float64) bool {
	hit := -1
	for i, a := range s.aliens {
		if math.Abs(b.x-float64(a.X)) > alienHitRadius {
			continue
		}
		// Sweep the segment the bullet travelled this step so fast bullets
		// cannot tunnel through a row.
		if float64(a.Y) < b.y-1 || float64(a.Y) > prevY+1 {
			continue
		}
		if hit == -1 || a.Y > s.aliens[hit].Y {
			hit = i
		}
	}
	if hit != -1 {
		a := s.aliens[hit]
		s.score += rowScore(a.Row, s.cfg.Rows)
		s.aliens = append(s.aliens[:hit], s.aliens[hit+1:]...)
		if len(s.aliens) == 0 {
			s.waveTimer = 0
		}
		s.maybeDropPowerUp(a)
		return true
	}
	return s.bulletHitsUFO(b, prevY)
}

func (s *State) bulletHitsUFO(b *projectile, prevY float64) bool {
	if s.ufo == nil {
		return false
	}
	if math.Abs(b.x-s.ufo.x) > ufoHitRadius {
		return false
	}
	if s.ufo.y < b.y-1 || s.ufo.y > prevY+1 {
		return false
	}
	if s.cfg.UFOBonus > 0 {
		s.score += s.cfg.UFOBonus
	}
	s.ufo = nil
	s.ufoTimer = 0
	return true
}

func (s *State) maybeDropPowerUp(a Alien) {
	if s.cfg.PowerUpDropPercent <= 0 || s.cfg.PowerUpFallSpeed <= 0 {
		return
	}
	rate := s.cfg.PowerUpDropPercent
	if rate > maxPowerUpDropRate {
		rate = maxPowerUpDropRate
	}
	if s.rnd.Intn(maxPowerUpDropRate) >= rate {
		return
	}
	s.powerUps = append(s.powerUps, powerUp{
		id: s.newID(),
		x:  float64(a.X),
		y:  float64(a.Y),
	})
}

func (s *State) updateAlienBullets(dt time.Duration) {
	if len(s.alienBullets) == 0 {
		return
	}

	speed := float64(s.cfg.AlienBulletSpeed) * dt.Seconds()
	remaining := s.alienBullets[:0]
	playerHit := false
	for _, b := range s.alienBullets {
		prevY := b.y
		b.y += speed
		if s.hitBunker(b.x, prevY, b.y, false) {
			continue
		}
		if !playerHit && s.bombHitsPlayer(prevY, b) {
			playerHit = true
			continue
		}
		if b.y <= float64(s.cfg.Height) {
			remaining = append(remaining, b)
		}
	}
	s.alienBullets = remaining

	if playerHit {
		s.alienBullets = nil
		s.loseLife()
	}
}

func (s *State) bombHitsPlayer(prevY float64, b projectile) bool {
	if math.Abs(b.x-float64(s.PlayerX())) > playerHitRadius {
		return false
	}
	top := float64(s.playerY - 1)
	bottom := float64(s.playerY + 1)
	return b.y >= top && prevY <= bottom
}

// hitBunker destroys the nearest intact block in the swept segment and reports
// whether the projectile was consumed. fromBelow selects the block closest to
// the bottom for upward shots and the closest to the top for downward bombs.
func (s *State) hitBunker(x, lowY, highY float64, fromBelow bool) bool {
	if len(s.bunkers) == 0 {
		return false
	}

	col := int(math.Round(x))
	bestRow := -1
	bestBunker := -1
	bestCol := 0
	for bi := range s.bunkers {
		b := &s.bunkers[bi]
		c := col - b.x
		if c < 0 || c >= b.width {
			continue
		}
		for r := 0; r < b.height; r++ {
			top := float64(b.y + r)
			bottom := top + 1
			if bottom < lowY || top > highY {
				continue
			}
			if bestRow == -1 || (fromBelow && r > bestRow) || (!fromBelow && r < bestRow) {
				bestRow = r
				bestBunker = bi
				bestCol = c
			}
		}
	}
	if bestBunker < 0 {
		return false
	}

	b := &s.bunkers[bestBunker]
	b.cells[bestRow*b.width+bestCol] = false
	return true
}

func (s *State) updateUFO(dt time.Duration) {
	if s.cfg.UFOEvery <= 0 || s.cfg.UFOSpeed <= 0 {
		return
	}

	if s.ufo != nil {
		s.ufo.x += float64(s.ufo.dir) * float64(s.cfg.UFOSpeed) * dt.Seconds()
		if s.ufo.dir > 0 && s.ufo.x > float64(s.cfg.Width) {
			s.ufo = nil
			s.ufoTimer = 0
		} else if s.ufo.dir < 0 && s.ufo.x < -1 {
			s.ufo = nil
			s.ufoTimer = 0
		}
		return
	}

	s.ufoTimer += dt
	if s.ufoTimer < s.cfg.UFOEvery {
		return
	}
	s.ufoTimer = 0
	s.spawnUFO()
}

func (s *State) spawnUFO() {
	y := float64(ufoTopRow)
	if y >= float64(s.cfg.Height)/4 {
		y = 0
	}

	u := &ufo{id: s.newID(), y: y}
	if s.rnd.Intn(2) == 0 {
		u.x = -1
		u.dir = 1
	} else {
		u.x = float64(s.cfg.Width)
		u.dir = -1
	}
	s.ufo = u
}

func (s *State) updatePowerUps(dt time.Duration) {
	if len(s.powerUps) == 0 {
		return
	}

	speed := float64(s.cfg.PowerUpFallSpeed) * dt.Seconds()
	remaining := s.powerUps[:0]
	for _, p := range s.powerUps {
		prevY := p.y
		p.y += speed
		if s.powerUpCollected(prevY, p) {
			if s.cfg.RapidFireDuration > 0 {
				s.rapidFireRemaining = s.cfg.RapidFireDuration
			}
			continue
		}
		if p.y <= float64(s.cfg.Height) {
			remaining = append(remaining, p)
		}
	}
	s.powerUps = remaining
}

func (s *State) powerUpCollected(prevY float64, p powerUp) bool {
	if math.Abs(p.x-float64(s.PlayerX())) > playerHitRadius {
		return false
	}
	top := float64(s.playerY - 1)
	bottom := float64(s.playerY + 1)
	return p.y >= top && prevY <= bottom
}

func (s *State) updateRapidFire(dt time.Duration) {
	if s.rapidFireRemaining <= 0 {
		return
	}
	s.rapidFireRemaining -= dt
	if s.rapidFireRemaining < 0 {
		s.rapidFireRemaining = 0
	}
}

func (s *State) loseLife() {
	if s.lives > 0 {
		s.lives--
	}
	s.playerX = float64(s.cfg.Width / 2)

	// Losing a life clears the transient bonus state.
	s.ufo = nil
	s.ufoTimer = 0
	s.powerUps = nil
	s.rapidFireRemaining = 0

	if s.lives <= 0 {
		s.lives = 0
		s.gameOver = true
	}
}

func (s *State) updateGameState(dt time.Duration) {
	if s.gameOver {
		return
	}
	if len(s.aliens) == 0 {
		s.waveTimer += dt
		if s.waveTimer >= waveSpawnDelay {
			s.wave++
			s.spawnFormation()
		}
		return
	}

	limit := s.playerY - 1
	for _, a := range s.aliens {
		if a.Y >= limit {
			s.gameOver = true
			return
		}
	}
}

func rowScore(row, rows int) int {
	switch {
	case rows >= 5:
		switch {
		case row <= 1:
			return 30
		case row <= 3:
			return 20
		default:
			return 10
		}
	case rows == 4:
		switch {
		case row == 0:
			return 30
		case row <= 2:
			return 20
		default:
			return 10
		}
	default:
		score := 10 * (rows - row)
		if score < 10 {
			score = 10
		}
		return score
	}
}

func (s *State) newID() int {
	s.nextID++
	return s.nextID
}

// View accessors -----------------------------------------------------------

// PlayerX is the ship position in playfield cells.
func (s *State) PlayerX() int {
	return int(math.Round(s.playerX))
}

// PlayerY is the ship row in playfield cells.
func (s *State) PlayerY() int {
	return s.playerY
}

// PlayerPosition returns the fractional ship position for smooth rendering.
func (s *State) PlayerPosition() (x, y float64) {
	return s.playerX, float64(s.playerY)
}

// Score reports the current score.
func (s *State) Score() int { return s.score }

// Lives reports the remaining lives.
func (s *State) Lives() int { return s.lives }

// Wave reports the current wave, starting at 1.
func (s *State) Wave() int { return s.wave }

// GameOver reports whether the game has ended.
func (s *State) GameOver() bool { return s.gameOver }

// Aliens returns the living aliens.
func (s *State) Aliens() []Alien {
	return append([]Alien(nil), s.aliens...)
}

// PlayerBullet returns the first in-flight player bullet, if any.
func (s *State) PlayerBullet() (Bullet, bool) {
	if len(s.playerBullets) == 0 {
		return Bullet{}, false
	}
	b := s.playerBullets[0]
	return Bullet{X: int(math.Round(b.x)), Y: int(math.Round(b.y))}, true
}

// PlayerBullets returns every in-flight player bullet with fractional
// coordinates and a stable ID.
func (s *State) PlayerBullets() []ProjectileView {
	out := make([]ProjectileView, len(s.playerBullets))
	for i, b := range s.playerBullets {
		out[i] = ProjectileView{ID: b.id, X: b.x, Y: b.y}
	}
	return out
}

// AlienBullets returns the alien bombs currently on the field.
func (s *State) AlienBullets() []Bullet {
	out := make([]Bullet, len(s.alienBullets))
	for i, b := range s.alienBullets {
		out[i] = Bullet{X: int(math.Round(b.x)), Y: int(math.Round(b.y))}
	}
	return out
}

// AlienBulletViews returns the alien bombs with fractional coordinates and
// stable IDs.
func (s *State) AlienBulletViews() []ProjectileView {
	out := make([]ProjectileView, len(s.alienBullets))
	for i, b := range s.alienBullets {
		out[i] = ProjectileView{ID: b.id, X: b.x, Y: b.y}
	}
	return out
}

// UFOView reports the bonus UFO, if one is crossing the field.
func (s *State) UFOView() (UFOState, bool) {
	if s.ufo == nil {
		return UFOState{}, false
	}
	return UFOState{ID: s.ufo.id, X: s.ufo.x, Y: s.ufo.y}, true
}

// Bunkers returns copies of the destructible shields.
func (s *State) Bunkers() []Bunker {
	out := make([]Bunker, len(s.bunkers))
	for i, b := range s.bunkers {
		out[i] = Bunker{
			X:      b.x,
			Y:      b.y,
			Width:  b.width,
			Height: b.height,
			Cells:  append([]bool(nil), b.cells...),
		}
	}
	return out
}

// PowerUps returns the falling rapid-fire pickups.
func (s *State) PowerUps() []PowerUp {
	out := make([]PowerUp, len(s.powerUps))
	for i, p := range s.powerUps {
		out[i] = PowerUp{ID: p.id, X: p.x, Y: p.y}
	}
	return out
}

// FormationPhase counts formation steps since the last reset; clients use its
// parity to animate the alien legs.
func (s *State) FormationPhase() int { return s.formationPhase }

// RapidFireRemaining reports how long rapid fire stays active.
func (s *State) RapidFireRemaining() time.Duration {
	if s.rapidFireRemaining < 0 {
		return 0
	}
	return s.rapidFireRemaining
}

// fixedRand is the fallback used when New receives a nil Rand. It always
// selects the last option, which keeps the simulation deterministic.
type fixedRand struct{}

func (fixedRand) Intn(n int) int {
	if n <= 0 {
		return 0
	}
	return n - 1
}
