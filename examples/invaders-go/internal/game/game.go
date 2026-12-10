// Package game implements a deterministic Space Invaders simulation.
//
// The simulation is driven by fixed ticks. There is no randomness and no
// wall-clock dependency: the same sequence of inputs and ticks always yields
// the same state, which keeps the game unit-testable and the HTTP layer thin.
package game

// Board and entity dimensions. All values are in pixels unless noted.
const (
	Width  = 800
	Height = 600

	PlayerW     = 40
	PlayerH     = 20
	PlayerY     = 550
	PlayerSpeed = 24

	AliensRows  = 5
	AliensCols  = 11
	AlienW      = 32
	AlienH      = 24
	AlienGapX   = 16
	AlienGapY   = 16
	AlienStartX = 144
	AlienStartY = 60

	// The formation shifts every AlienStepEvery ticks.
	AlienStepEvery = 8
	AlienStepX     = 8
	AlienDropY     = 16

	// AlienFireEvery controls the round-robin firing cadence.
	AlienFireEvery = 20

	PlayerBulletW     = 4
	PlayerBulletH     = 12
	PlayerBulletSpeed = 28

	AlienBulletW     = 6
	AlienBulletH     = 14
	AlienBulletSpeed = 14

	MaxPlayerBullets = 1

	StartLives = 3
)

// Direction is the horizontal movement requested for the player.
type Direction int

const (
	DirNone Direction = iota
	DirLeft
	DirRight
)

// Status describes the current phase of a game.
type Status int

const (
	StatusPlaying Status = iota
	StatusWon
	StatusGameOver
)

// String returns the stable identifier used in templates and tests.
func (s Status) String() string {
	switch s {
	case StatusPlaying:
		return "playing"
	case StatusWon:
		return "won"
	case StatusGameOver:
		return "game_over"
	default:
		return "unknown"
	}
}

// Sprite is an axis-aligned rectangle on the board.
type Sprite struct {
	X, Y, W, H int
}

// Alien is one member of the formation.
type Alien struct {
	X, Y, W, H int
	Row, Col   int
	Alive      bool
}

// Bullet is a projectile. Player bullets travel up, alien bullets down.
type Bullet struct {
	X, Y, W, H int
}

// Game is the complete mutable state of one playthrough.
type Game struct {
	PlayerX   int
	Lives     int
	Score     int
	Status    Status
	Direction Direction

	Aliens        []Alien
	PlayerBullets []Bullet
	AlienBullets  []Bullet

	tick        int
	nextFireCol int
	alienDir    int // +1 moves right, -1 moves left
}

// New returns a fresh game in the initial state.
func New() *Game {
	g := &Game{
		PlayerX:   (Width - PlayerW) / 2,
		Lives:     StartLives,
		Status:    StatusPlaying,
		Direction: DirNone,
		alienDir:  1,
	}
	g.Aliens = make([]Alien, 0, AliensRows*AliensCols)
	for row := 0; row < AliensRows; row++ {
		for col := 0; col < AliensCols; col++ {
			g.Aliens = append(g.Aliens, Alien{
				X:     AlienStartX + col*(AlienW+AlienGapX),
				Y:     AlienStartY + row*(AlienH+AlienGapY),
				W:     AlienW,
				H:     AlienH,
				Row:   row,
				Col:   col,
				Alive: true,
			})
		}
	}
	return g
}

// Playing reports whether the game still accepts input and ticks.
func (g *Game) Playing() bool {
	return g.Status == StatusPlaying
}

// SetDirection requests horizontal player movement. It is ignored once the
// game has ended.
func (g *Game) SetDirection(d Direction) {
	if !g.Playing() {
		return
	}
	g.Direction = d
}

// Shoot fires a player bullet unless the game is over or the bullet limit is
// already reached.
func (g *Game) Shoot() {
	if !g.Playing() || len(g.PlayerBullets) >= MaxPlayerBullets {
		return
	}
	g.PlayerBullets = append(g.PlayerBullets, Bullet{
		X: g.PlayerX + (PlayerW-PlayerBulletW)/2,
		Y: PlayerY - PlayerBulletH,
		W: PlayerBulletW,
		H: PlayerBulletH,
	})
}

// Tick advances the simulation by one fixed step.
func (g *Game) Tick() {
	if !g.Playing() {
		return
	}
	g.tick++

	g.movePlayer()
	g.moveBullets()

	if g.tick%AlienStepEvery == 0 {
		g.stepAliens()
		if !g.Playing() {
			return
		}
	}

	if g.tick%AlienFireEvery == 0 {
		g.fireAlien()
	}

	g.collidePlayerBullets()
	if g.Playing() {
		g.collideAlienBullets()
	}
}

func (g *Game) movePlayer() {
	switch g.Direction {
	case DirLeft:
		g.PlayerX -= PlayerSpeed
	case DirRight:
		g.PlayerX += PlayerSpeed
	}
	if g.PlayerX < 0 {
		g.PlayerX = 0
	}
	if g.PlayerX > Width-PlayerW {
		g.PlayerX = Width - PlayerW
	}
}

func (g *Game) moveBullets() {
	keptPlayers := g.PlayerBullets[:0]
	for _, b := range g.PlayerBullets {
		b.Y -= PlayerBulletSpeed
		if b.Y+b.H < 0 {
			continue
		}
		keptPlayers = append(keptPlayers, b)
	}
	g.PlayerBullets = keptPlayers

	keptAliens := g.AlienBullets[:0]
	for _, b := range g.AlienBullets {
		b.Y += AlienBulletSpeed
		if b.Y > Height {
			continue
		}
		keptAliens = append(keptAliens, b)
	}
	g.AlienBullets = keptAliens
}

// stepAliens shifts the living formation. At a wall it drops down and
// reverses instead of moving horizontally.
func (g *Game) stepAliens() {
	minX, maxX := 0, 0
	found := false
	for _, a := range g.Aliens {
		if !a.Alive {
			continue
		}
		if !found {
			minX, maxX = a.X, a.X
			found = true
			continue
		}
		if a.X < minX {
			minX = a.X
		}
		if a.X > maxX {
			maxX = a.X
		}
	}
	if !found {
		return
	}

	hitWall := false
	if g.alienDir > 0 {
		hitWall = maxX+AlienStepX+AlienW > Width
	} else {
		hitWall = minX-AlienStepX < 0
	}

	for i := range g.Aliens {
		if !g.Aliens[i].Alive {
			continue
		}
		if hitWall {
			g.Aliens[i].Y += AlienDropY
		} else {
			g.Aliens[i].X += g.alienDir * AlienStepX
		}
	}
	if hitWall {
		g.alienDir = -g.alienDir
	}

	for _, a := range g.Aliens {
		if a.Alive && a.Y+AlienH >= PlayerY {
			g.Status = StatusGameOver
			return
		}
	}
}

// fireAlien makes the lowest living alien in the next round-robin column fire.
func (g *Game) fireAlien() {
	col := g.nextFireCol % AliensCols
	g.nextFireCol++

	idx := -1
	for i := range g.Aliens {
		a := g.Aliens[i]
		if !a.Alive || a.Col != col {
			continue
		}
		if idx == -1 || a.Y > g.Aliens[idx].Y {
			idx = i
		}
	}
	if idx == -1 {
		return
	}

	a := g.Aliens[idx]
	g.AlienBullets = append(g.AlienBullets, Bullet{
		X: a.X + (AlienW-AlienBulletW)/2,
		Y: a.Y + AlienH,
		W: AlienBulletW,
		H: AlienBulletH,
	})
}

func (g *Game) collidePlayerBullets() {
	if len(g.PlayerBullets) == 0 {
		return
	}

	kept := g.PlayerBullets[:0]
	for _, b := range g.PlayerBullets {
		hit := false
		for i := range g.Aliens {
			a := &g.Aliens[i]
			if !a.Alive {
				continue
			}
			if overlaps(Sprite{b.X, b.Y, b.W, b.H}, Sprite{a.X, a.Y, a.W, a.H}) {
				a.Alive = false
				g.Score += pointsForRow(a.Row)
				hit = true
				break
			}
		}
		if !hit {
			kept = append(kept, b)
		}
	}
	g.PlayerBullets = kept

	if !g.anyAlienAlive() {
		g.Status = StatusWon
	}
}

func (g *Game) collideAlienBullets() {
	if len(g.AlienBullets) == 0 {
		return
	}

	player := Sprite{g.PlayerX, PlayerY, PlayerW, PlayerH}
	hit := false
	for _, b := range g.AlienBullets {
		if overlaps(Sprite{b.X, b.Y, b.W, b.H}, player) {
			hit = true
			break
		}
	}
	if !hit {
		return
	}

	// A hit clears every alien bullet and resets the player to the start.
	g.AlienBullets = nil
	g.Lives--
	g.PlayerX = (Width - PlayerW) / 2
	if g.Lives <= 0 {
		g.Lives = 0
		g.Status = StatusGameOver
	}
}

func (g *Game) anyAlienAlive() bool {
	for _, a := range g.Aliens {
		if a.Alive {
			return true
		}
	}
	return false
}

func pointsForRow(row int) int {
	switch row {
	case 0:
		return 30
	case 1:
		return 20
	default:
		return 10
	}
}

func overlaps(a, b Sprite) bool {
	return a.X < b.X+b.W && a.X+a.W > b.X && a.Y < b.Y+b.H && a.Y+a.H > b.Y
}

// AlienView is the render-friendly view of one living alien.
type AlienView struct {
	Sprite
	Row int
}

// Snapshot is an immutable copy of the state needed for rendering.
type Snapshot struct {
	Player        Sprite
	Aliens        []AlienView
	PlayerBullets []Sprite
	AlienBullets  []Sprite
	Score         int
	Lives         int
	Status        Status
}

// Playing reports whether the snapshot belongs to a running game.
func (s Snapshot) Playing() bool {
	return s.Status == StatusPlaying
}

// Snapshot returns a deep copy of the visible game state. Living aliens are
// the only ones included; mutating the result never affects the game.
func (g *Game) Snapshot() Snapshot {
	s := Snapshot{
		Player: Sprite{X: g.PlayerX, Y: PlayerY, W: PlayerW, H: PlayerH},
		Score:  g.Score,
		Lives:  g.Lives,
		Status: g.Status,
	}

	s.Aliens = make([]AlienView, 0, len(g.Aliens))
	for _, a := range g.Aliens {
		if !a.Alive {
			continue
		}
		s.Aliens = append(s.Aliens, AlienView{
			Sprite: Sprite{X: a.X, Y: a.Y, W: a.W, H: a.H},
			Row:    a.Row,
		})
	}

	s.PlayerBullets = make([]Sprite, 0, len(g.PlayerBullets))
	for _, b := range g.PlayerBullets {
		s.PlayerBullets = append(s.PlayerBullets, Sprite{X: b.X, Y: b.Y, W: b.W, H: b.H})
	}

	s.AlienBullets = make([]Sprite, 0, len(g.AlienBullets))
	for _, b := range g.AlienBullets {
		s.AlienBullets = append(s.AlienBullets, Sprite{X: b.X, Y: b.Y, W: b.W, H: b.H})
	}

	return s
}
