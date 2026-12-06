// Package game implements the complete, server-authoritative Space Invaders
// simulation. It has no knowledge of HTTP, HTML or wall-clock time: callers
// advance the world by passing an explicit delta to Step.
package game

import "math/rand"

// Status describes the lifecycle of a game.
type Status int

const (
	// Playing means the simulation is advancing.
	Playing Status = iota
	// GameOver is reached when the player has no lives left or an alien
	// descends to the player's line.
	GameOver
	// Won is reached when every alien has been destroyed.
	Won
)

// String renders the status for logs and debug output.
func (s Status) String() string {
	switch s {
	case Playing:
		return "Playing"
	case GameOver:
		return "GameOver"
	case Won:
		return "Won"
	default:
		return "Unknown"
	}
}

// Logical board dimensions. The renderer scales these to the viewport with
// percentages, so the values only define the simulation's aspect and units.
const (
	BoardWidth  = 800.0
	BoardHeight = 600.0
)

// Player tuning.
const (
	PlayerWidth  = 48.0
	PlayerHeight = 20.0
	PlayerSpeed  = 300.0 // units per second
	PlayerMargin = 20.0  // distance from the bottom edge
)

// Projectile tuning.
const (
	BulletWidth       = 4.0
	BulletHeight      = 10.0
	PlayerBulletSpeed = 500.0 // units per second, upwards
	AlienBulletSpeed  = 220.0 // units per second, downwards

	FireCooldown     = 0.30 // seconds between player shots
	MaxPlayerBullets = 2    // in flight at once
	MaxAlienBullets  = 6    // in flight at once
)

// Alien formation tuning.
const (
	AlienWidth  = 32.0
	AlienHeight = 24.0
	AlienRows   = 5
	AlienCols   = 8

	FormationLeft = 216.0 // left edge of the first column
	FormationTop  = 70.0  // top edge of the first row
	FormationGapX = 16.0
	FormationGapY = 16.0

	BaseFormationSpeed = 40.0 // units per second at full strength
	SpeedPerLoss       = 6.0  // extra speed per destroyed alien
	DropStep           = 20.0 // vertical drop after touching an edge
)

// Gameplay rules.
const (
	InitialLives           = 3
	PointsPerAlien         = 10
	AlienBulletMinInterval = 0.9
	AlienBulletJitter      = 0.7
)

// Alien is one member of the invading formation.
type Alien struct {
	Rect
	Row   int
	Col   int
	Alive bool
}

// State is an immutable, detached view of a Game, safe to hand to renderers
// and tests.
type State struct {
	Width  float64
	Height float64
	Status Status

	Score int
	Lives int

	Player        Rect
	Aliens        []Alien
	PlayerBullets []Rect
	AlienBullets  []Rect
}

// Game holds the complete mutable simulation state.
//
// The layout of the exported-for-tests fields is load-bearing: the test suite
// is internal to this package and places actors deterministically.
type Game struct {
	seed int64
	rng  *rand.Rand

	player        Rect
	aliens        []Alien
	playerBullets []Rect
	alienBullets  []Rect

	score  int
	lives  int
	status Status

	dir            int  // formation travel direction: +1 right, -1 left
	leftHeld       bool // left movement key currently pressed
	rightHeld      bool // right movement key currently pressed
	fireRequested  bool // fire input pending for the next Step
	fireCooldown   float64
	alienFireTimer float64
}

// New creates a game with the given random seed. Identical seeds and inputs
// always produce identical states.
func New(seed int64) *Game {
	g := &Game{seed: seed}
	g.Reset()
	return g
}

// Reset restores the initial formation, score, lives and all timers. It is
// safe to call before the first Step and after the game has ended.
func (g *Game) Reset() {
	g.rng = rand.New(rand.NewSource(g.seed))

	g.player = Rect{
		X: (BoardWidth - PlayerWidth) / 2,
		Y: BoardHeight - PlayerMargin - PlayerHeight,
		W: PlayerWidth,
		H: PlayerHeight,
	}
	g.aliens = newFormation()

	g.playerBullets = nil
	g.alienBullets = nil

	g.score = 0
	g.lives = InitialLives
	g.status = Playing

	g.dir = 1
	g.leftHeld = false
	g.rightHeld = false
	g.fireRequested = false
	g.fireCooldown = 0
	g.alienFireTimer = AlienBulletMinInterval + g.rng.Float64()*AlienBulletJitter
}

// SetMove records the state of a movement key. dir < 0 is left, dir > 0 is
// right. Releasing one direction leaves the other unaffected, so both keys
// pressed at once cancel out.
func (g *Game) SetMove(dir int, pressed bool) {
	switch {
	case dir < 0:
		g.leftHeld = pressed
	case dir > 0:
		g.rightHeld = pressed
	}
}

// RequestFire queues a shot. It is consumed by the next Step and is subject to
// the cooldown and in-flight bullet limit at that moment.
func (g *Game) RequestFire() {
	g.fireRequested = true
}

// Step advances the simulation by dt seconds. Games that are not Playing are
// frozen, so calling Step after GameOver or a win is a no-op.
func (g *Game) Step(dt float64) {
	if g.status != Playing || dt < 0 {
		return
	}

	g.updateFiring(dt)
	g.updatePlayer(dt)
	g.updateBullets(dt)
	g.updateFormation(dt)
	g.updateAlienFiring(dt)
	g.resolveCollisions()
	g.updateStatus()
}

// Snapshot returns a deep copy of the current state.
func (g *Game) Snapshot() State {
	return State{
		Width:         BoardWidth,
		Height:        BoardHeight,
		Status:        g.status,
		Score:         g.score,
		Lives:         g.lives,
		Player:        g.player,
		Aliens:        append([]Alien(nil), g.aliens...),
		PlayerBullets: append([]Rect(nil), g.playerBullets...),
		AlienBullets:  append([]Rect(nil), g.alienBullets...),
	}
}

func newFormation() []Alien {
	aliens := make([]Alien, 0, AlienRows*AlienCols)
	for row := 0; row < AlienRows; row++ {
		for col := 0; col < AlienCols; col++ {
			aliens = append(aliens, Alien{
				Rect: Rect{
					X: FormationLeft + float64(col)*(AlienWidth+FormationGapX),
					Y: FormationTop + float64(row)*(AlienHeight+FormationGapY),
					W: AlienWidth,
					H: AlienHeight,
				},
				Row:   row,
				Col:   col,
				Alive: true,
			})
		}
	}
	return aliens
}

func (g *Game) updateFiring(dt float64) {
	if g.fireRequested {
		g.fireRequested = false
		if g.fireCooldown <= 0 && len(g.playerBullets) < MaxPlayerBullets {
			g.playerBullets = append(g.playerBullets, Rect{
				X: g.player.X + g.player.W/2 - BulletWidth/2,
				Y: g.player.Y - BulletHeight,
				W: BulletWidth,
				H: BulletHeight,
			})
			g.fireCooldown = FireCooldown
		}
	}
	if g.fireCooldown > 0 {
		g.fireCooldown -= dt
		if g.fireCooldown < 0 {
			g.fireCooldown = 0
		}
	}
}

func (g *Game) updatePlayer(dt float64) {
	direction := 0
	if g.leftHeld {
		direction--
	}
	if g.rightHeld {
		direction++
	}
	if direction == 0 {
		return
	}
	g.player.X += float64(direction) * PlayerSpeed * dt
	if g.player.X < 0 {
		g.player.X = 0
	}
	if maxX := BoardWidth - g.player.W; g.player.X > maxX {
		g.player.X = maxX
	}
}

func (g *Game) updateBullets(dt float64) {
	playerBullets := g.playerBullets[:0]
	for _, b := range g.playerBullets {
		b.Y -= PlayerBulletSpeed * dt
		if b.Y+b.H > 0 {
			playerBullets = append(playerBullets, b)
		}
	}
	g.playerBullets = playerBullets

	alienBullets := g.alienBullets[:0]
	for _, b := range g.alienBullets {
		b.Y += AlienBulletSpeed * dt
		if b.Y < BoardHeight {
			alienBullets = append(alienBullets, b)
		}
	}
	g.alienBullets = alienBullets
}

func (g *Game) updateFormation(dt float64) {
	alive := 0
	minX := BoardWidth
	maxX := 0.0
	found := false
	for _, a := range g.aliens {
		if !a.Alive {
			continue
		}
		alive++
		if !found {
			minX, maxX = a.X, a.X+a.W
			found = true
		}
		if a.X < minX {
			minX = a.X
		}
		if a.X+a.W > maxX {
			maxX = a.X + a.W
		}
	}
	if alive == 0 {
		return
	}

	speed := BaseFormationSpeed + float64(AlienRows*AlienCols-alive)*SpeedPerLoss
	dx := float64(g.dir) * speed * dt

	// Touching a wall reverses the whole formation and drops it one step. The
	// horizontal move is skipped for that tick so aliens never leave the board.
	if minX+dx < 0 || maxX+dx > BoardWidth {
		g.dir = -g.dir
		for i := range g.aliens {
			if g.aliens[i].Alive {
				g.aliens[i].Y += DropStep
			}
		}
		return
	}

	for i := range g.aliens {
		if g.aliens[i].Alive {
			g.aliens[i].X += dx
		}
	}
}

func (g *Game) updateAlienFiring(dt float64) {
	g.alienFireTimer -= dt
	if g.alienFireTimer > 0 {
		return
	}
	g.alienFireTimer = AlienBulletMinInterval + g.rng.Float64()*AlienBulletJitter

	columns := g.occupiedColumns()
	if len(columns) == 0 || len(g.alienBullets) >= MaxAlienBullets {
		return
	}

	col := columns[g.rng.Intn(len(columns))]
	shooter := g.lowestAlienInColumn(col)
	if shooter == nil {
		return
	}
	g.alienBullets = append(g.alienBullets, Rect{
		X: shooter.X + shooter.W/2 - BulletWidth/2,
		Y: shooter.Y + shooter.H,
		W: BulletWidth,
		H: BulletHeight,
	})
}

// occupiedColumns lists the columns that still have a living alien. The order
// follows the underlying slice, keeping random selection deterministic.
func (g *Game) occupiedColumns() []int {
	seen := make(map[int]bool, AlienCols)
	columns := make([]int, 0, AlienCols)
	for _, a := range g.aliens {
		if !a.Alive || seen[a.Col] {
			continue
		}
		seen[a.Col] = true
		columns = append(columns, a.Col)
	}
	return columns
}

func (g *Game) lowestAlienInColumn(col int) *Alien {
	var lowest *Alien
	for i := range g.aliens {
		a := &g.aliens[i]
		if !a.Alive || a.Col != col {
			continue
		}
		if lowest == nil || a.Y > lowest.Y {
			lowest = a
		}
	}
	return lowest
}

func (g *Game) resolveCollisions() {
	// Player bullets destroy the first alien they touch.
	surviving := g.playerBullets[:0]
	for _, b := range g.playerBullets {
		hit := false
		for i := range g.aliens {
			a := &g.aliens[i]
			if !a.Alive {
				continue
			}
			if Overlaps(b, a.Rect) {
				a.Alive = false
				g.score += PointsPerAlien
				hit = true
				break
			}
		}
		if !hit {
			surviving = append(surviving, b)
		}
	}
	g.playerBullets = surviving

	// A single alien bullet hit costs a life and clears the volley so that
	// several bullets arriving in the same tick cannot drain multiple lives.
	for _, b := range g.alienBullets {
		if Overlaps(b, g.player) {
			g.lives--
			g.alienBullets = nil
			break
		}
	}
}

func (g *Game) updateStatus() {
	if g.lives <= 0 {
		g.status = GameOver
		return
	}

	alive := 0
	for _, a := range g.aliens {
		if !a.Alive {
			continue
		}
		alive++
		if a.Y+a.H >= g.player.Y {
			g.status = GameOver
			return
		}
	}
	if alive == 0 {
		g.status = Won
	}
}
