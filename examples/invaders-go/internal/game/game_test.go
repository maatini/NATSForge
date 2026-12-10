package game

import (
	"fmt"
	"testing"
)

// NOTE: These tests are written before the implementation and describe the
// contract from the implementation plan. They must stay deterministic: no
// sleeps, no randomness, no wall-clock time.

// alienIndex returns the index of the alien at (row, col).
func alienIndex(t *testing.T, g *Game, row, col int) int {
	t.Helper()
	for i := range g.Aliens {
		if g.Aliens[i].Row == row && g.Aliens[i].Col == col {
			return i
		}
	}
	t.Fatalf("no alien found at row=%d col=%d", row, col)
	return -1
}

// lowestLivingInColumn returns the living alien with the largest Y (the
// lowest one on screen) in the given column.
func lowestLivingInColumn(t *testing.T, g *Game, col int) Alien {
	t.Helper()
	best := -1
	for i := range g.Aliens {
		a := g.Aliens[i]
		if !a.Alive || a.Col != col {
			continue
		}
		if best == -1 || g.Aliens[best].Y < a.Y {
			best = i
		}
	}
	if best == -1 {
		t.Fatalf("no living alien in column %d", col)
	}
	return g.Aliens[best]
}

func hasBullet(bullets []Bullet, want Bullet) bool {
	for _, b := range bullets {
		if b == want {
			return true
		}
	}
	return false
}

func TestNewInitialState(t *testing.T) {
	g := New()
	if g == nil {
		t.Fatal("New() returned nil")
	}

	if got, want := len(g.Aliens), AliensRows*AliensCols; got != want {
		t.Fatalf("alien count = %d, want %d", got, want)
	}

	seen := make(map[[2]int]bool)
	for _, a := range g.Aliens {
		if !a.Alive {
			t.Errorf("alien row=%d col=%d starts dead", a.Row, a.Col)
		}
		if a.Row < 0 || a.Row >= AliensRows || a.Col < 0 || a.Col >= AliensCols {
			t.Errorf("alien has out-of-range row/col: row=%d col=%d", a.Row, a.Col)
		}
		key := [2]int{a.Row, a.Col}
		if seen[key] {
			t.Errorf("duplicate alien at row=%d col=%d", a.Row, a.Col)
		}
		seen[key] = true

		if a.W != AlienW || a.H != AlienH {
			t.Errorf("alien row=%d col=%d size = %dx%d, want %dx%d", a.Row, a.Col, a.W, a.H, AlienW, AlienH)
		}
		wantX := AlienStartX + a.Col*(AlienW+AlienGapX)
		wantY := AlienStartY + a.Row*(AlienH+AlienGapY)
		if a.X != wantX || a.Y != wantY {
			t.Errorf("alien row=%d col=%d at (%d,%d), want (%d,%d)", a.Row, a.Col, a.X, a.Y, wantX, wantY)
		}
	}
	if len(seen) != AliensRows*AliensCols {
		t.Errorf("unique alien count = %d, want %d", len(seen), AliensRows*AliensCols)
	}

	if g.Lives != 3 {
		t.Errorf("Lives = %d, want 3", g.Lives)
	}
	if g.Score != 0 {
		t.Errorf("Score = %d, want 0", g.Score)
	}
	if g.Status != StatusPlaying {
		t.Errorf("Status = %v, want playing", g.Status)
	}
	if g.Direction != DirNone {
		t.Errorf("Direction = %v, want DirNone", g.Direction)
	}

	wantPlayerX := (Width - PlayerW) / 2
	if wantPlayerX != 380 {
		t.Fatalf("test assumption broken: centered player X = %d, want 380", wantPlayerX)
	}
	if g.PlayerX != wantPlayerX {
		t.Errorf("PlayerX = %d, want %d", g.PlayerX, wantPlayerX)
	}
	if len(g.PlayerBullets) != 0 {
		t.Errorf("PlayerBullets = %d, want 0", len(g.PlayerBullets))
	}
	if len(g.AlienBullets) != 0 {
		t.Errorf("AlienBullets = %d, want 0", len(g.AlienBullets))
	}
	if !g.Playing() {
		t.Error("Playing() = false, want true")
	}

	snap := g.Snapshot()
	if got, want := len(snap.Aliens), AliensRows*AliensCols; got != want {
		t.Errorf("snapshot alien count = %d, want %d", got, want)
	}
	wantPlayer := Sprite{X: wantPlayerX, Y: PlayerY, W: PlayerW, H: PlayerH}
	if snap.Player != wantPlayer {
		t.Errorf("snapshot player = %+v, want %+v", snap.Player, wantPlayer)
	}
	if snap.Score != 0 || snap.Lives != 3 || snap.Status != StatusPlaying {
		t.Errorf("snapshot score/lives/status = %d/%d/%v, want 0/3/playing", snap.Score, snap.Lives, snap.Status)
	}
	if !snap.Playing() {
		t.Error("snapshot Playing() = false, want true")
	}
}

func TestStatusString(t *testing.T) {
	cases := []struct {
		status Status
		want   string
	}{
		{StatusPlaying, "playing"},
		{StatusWon, "won"},
		{StatusGameOver, "game_over"},
	}
	for _, tc := range cases {
		if got := tc.status.String(); got != tc.want {
			t.Errorf("Status(%d).String() = %q, want %q", int(tc.status), got, tc.want)
		}
	}
}

func TestPlayerMovementAndClamping(t *testing.T) {
	g := New()
	start := g.PlayerX

	g.SetDirection(DirRight)
	g.Tick()
	if got, want := g.PlayerX, start+PlayerSpeed; got != want {
		t.Fatalf("after moving right PlayerX = %d, want %d", got, want)
	}
	if g.PlayerX > Width-PlayerW {
		t.Fatalf("player escaped the board on the right: PlayerX = %d", g.PlayerX)
	}

	g.SetDirection(DirLeft)
	g.Tick()
	if got, want := g.PlayerX, start; got != want {
		t.Fatalf("after moving left PlayerX = %d, want %d", got, want)
	}

	g.SetDirection(DirNone)
	g.Tick()
	if got, want := g.PlayerX, start; got != want {
		t.Fatalf("DirNone must stop the player: PlayerX = %d, want %d", got, want)
	}

	// Right edge clamping.
	g.PlayerX = Width - PlayerW - 5
	g.SetDirection(DirRight)
	g.Tick()
	if got, want := g.PlayerX, Width-PlayerW; got != want {
		t.Fatalf("right clamp PlayerX = %d, want %d", got, want)
	}
	g.Tick()
	if got, want := g.PlayerX, Width-PlayerW; got != want {
		t.Fatalf("player must stay clamped at right edge: PlayerX = %d, want %d", got, want)
	}

	// Left edge clamping.
	g.PlayerX = 5
	g.SetDirection(DirLeft)
	g.Tick()
	if g.PlayerX != 0 {
		t.Fatalf("left clamp PlayerX = %d, want 0", g.PlayerX)
	}
	g.Tick()
	if g.PlayerX != 0 {
		t.Fatalf("player must stay clamped at left edge: PlayerX = %d, want 0", g.PlayerX)
	}
}

func TestShootCreatesBulletAndRespectsLimit(t *testing.T) {
	g := New()
	g.Shoot()
	if got := len(g.PlayerBullets); got != 1 {
		t.Fatalf("after first Shoot PlayerBullets = %d, want 1", got)
	}

	b := g.PlayerBullets[0]
	wantX := g.PlayerX + (PlayerW-PlayerBulletW)/2
	if b.X != wantX {
		t.Errorf("bullet X = %d, want centered at %d", b.X, wantX)
	}
	if b.W != PlayerBulletW || b.H != PlayerBulletH {
		t.Errorf("bullet size = %dx%d, want %dx%d", b.W, b.H, PlayerBulletW, PlayerBulletH)
	}
	if b.Y+b.H > PlayerY {
		t.Errorf("bullet spawns inside/below the player: Y=%d H=%d PlayerY=%d", b.Y, b.H, PlayerY)
	}

	// MaxPlayerBullets = 1: a second shot while one is active is a no-op.
	g.Shoot()
	if got := len(g.PlayerBullets); got != 1 {
		t.Fatalf("second Shoot created another bullet: count = %d, want 1", got)
	}

	// The bullet travels upwards.
	y0 := g.PlayerBullets[0].Y
	g.Tick()
	if got := len(g.PlayerBullets); got != 1 {
		t.Fatalf("bullet vanished too early: count = %d", got)
	}
	if got, want := g.PlayerBullets[0].Y, y0-PlayerBulletSpeed; got != want {
		t.Fatalf("bullet Y after tick = %d, want %d (moving up)", got, want)
	}

	// Once the bullet is fully above the board it is removed.
	g.PlayerBullets[0].Y = 0
	g.Tick()
	if got := len(g.PlayerBullets); got != 0 {
		t.Fatalf("off-screen bullet not removed: count = %d, want 0", got)
	}
}

func TestPlayerBulletScoresAndRemovesAlien(t *testing.T) {
	cases := []struct {
		row    int
		points int
	}{
		{0, 30},
		{1, 20},
		{2, 10},
		{3, 10},
		{4, 10},
	}
	for _, tc := range cases {
		t.Run(fmt.Sprintf("row%d", tc.row), func(t *testing.T) {
			g := New()
			idx := alienIndex(t, g, tc.row, 0)
			target := g.Aliens[idx]

			// Place the bullet so that after moving up by PlayerBulletSpeed
			// it overlaps the target alien.
			g.PlayerBullets = []Bullet{{
				X: target.X + 4,
				Y: target.Y + PlayerBulletSpeed,
				W: PlayerBulletW,
				H: PlayerBulletH,
			}}

			g.Tick()

			if g.Aliens[idx].Alive {
				t.Fatalf("alien row=%d must be destroyed", tc.row)
			}
			if got := g.Score; got != tc.points {
				t.Errorf("Score = %d, want %d for row %d", got, tc.points, tc.row)
			}
			if got := len(g.PlayerBullets); got != 0 {
				t.Errorf("player bullet not consumed: count = %d, want 0", got)
			}
			alive := 0
			for _, a := range g.Aliens {
				if a.Alive {
					alive++
				}
			}
			if want := AliensRows*AliensCols - 1; alive != want {
				t.Errorf("living aliens = %d, want %d", alive, want)
			}
			if g.Status != StatusPlaying {
				t.Errorf("Status = %v, want playing", g.Status)
			}
		})
	}
}

func TestAlienBulletHitsPlayer(t *testing.T) {
	g := New()
	g.PlayerX = 100
	g.Direction = DirNone
	g.AlienBullets = []Bullet{
		// Moves down by AlienBulletSpeed and then overlaps the player.
		{X: 110, Y: PlayerY - AlienBulletSpeed, W: AlienBulletW, H: AlienBulletH},
		// A second bullet elsewhere must be cleared as well.
		{X: 600, Y: 100, W: AlienBulletW, H: AlienBulletH},
	}

	g.Tick()

	if got, want := g.Lives, 2; got != want {
		t.Errorf("Lives = %d, want %d", got, want)
	}
	if got := len(g.AlienBullets); got != 0 {
		t.Errorf("AlienBullets after a hit = %d, want 0 (all cleared)", got)
	}
	if got, want := g.PlayerX, (Width-PlayerW)/2; got != want {
		t.Errorf("PlayerX after hit = %d, want start position %d", got, want)
	}
	if g.Status != StatusPlaying {
		t.Errorf("Status = %v, want playing", g.Status)
	}
}

func TestGameOverAfterLastLife(t *testing.T) {
	g := New()
	g.Lives = 1
	g.PlayerX = 100
	g.AlienBullets = []Bullet{{
		X: 110,
		Y: PlayerY - AlienBulletSpeed,
		W: AlienBulletW,
		H: AlienBulletH,
	}}

	g.Tick()

	if g.Status != StatusGameOver {
		t.Fatalf("Status = %v, want game_over", g.Status)
	}
	if g.Lives != 0 {
		t.Fatalf("Lives = %d, want 0", g.Lives)
	}
	if g.Playing() {
		t.Error("Playing() = true after game over")
	}

	// Everything is a no-op once the game is over.
	before := g.Snapshot()
	g.Tick()
	g.Tick()
	g.Shoot()
	g.SetDirection(DirRight)
	g.Tick()
	after := g.Snapshot()

	if after.Status != before.Status || after.Score != before.Score || after.Lives != before.Lives {
		t.Errorf("state changed after game over: before=%+v after=%+v", before, after)
	}
	if after.Player != before.Player {
		t.Errorf("player moved after game over: %+v -> %+v", before.Player, after.Player)
	}
	if len(after.PlayerBullets) != 0 {
		t.Errorf("Shoot after game over created bullets: %d", len(after.PlayerBullets))
	}
	if len(after.Aliens) != len(before.Aliens) {
		t.Errorf("aliens changed after game over: %d -> %d", len(before.Aliens), len(after.Aliens))
	}
}

func TestGameOverWhenAliensReachPlayer(t *testing.T) {
	g := New()
	idx := alienIndex(t, g, 4, 0)
	g.Aliens[idx].Y = PlayerY - AlienH + 2 // Y+H reaches the player's row

	for i := 0; i < AlienStepEvery; i++ {
		g.Tick()
	}

	if g.Status != StatusGameOver {
		t.Fatalf("Status = %v, want game_over once an alien reaches the player line", g.Status)
	}
	if g.Playing() {
		t.Error("Playing() = true after game over")
	}
}

func TestWinWhenAllAliensDestroyed(t *testing.T) {
	g := New()
	last := alienIndex(t, g, 4, 10)
	for i := range g.Aliens {
		if i != last {
			g.Aliens[i].Alive = false
		}
	}

	target := g.Aliens[last]
	g.PlayerBullets = []Bullet{{
		X: target.X + 4,
		Y: target.Y + PlayerBulletSpeed,
		W: PlayerBulletW,
		H: PlayerBulletH,
	}}

	g.Tick()

	if g.Status != StatusWon {
		t.Fatalf("Status = %v, want won after destroying the last alien", g.Status)
	}
	if got := g.Score; got != 10 {
		t.Errorf("Score = %d, want 10 (row 4 points)", got)
	}
	if got := len(g.PlayerBullets); got != 0 {
		t.Errorf("PlayerBullets = %d, want 0", got)
	}
	if g.Playing() {
		t.Error("Playing() = true after winning")
	}

	// No further effects after winning.
	before := g.Snapshot()
	g.Tick()
	g.Shoot()
	g.SetDirection(DirLeft)
	after := g.Snapshot()
	if after.Status != before.Status || after.Score != before.Score || after.Player != before.Player {
		t.Errorf("state changed after win: before=%+v after=%+v", before, after)
	}
	if len(after.Aliens) != 0 {
		t.Errorf("dead aliens reappeared after win: %d", len(after.Aliens))
	}
}

func TestFormationMovesStepsAndReverses(t *testing.T) {
	g := New()
	baseX := make([]int, len(g.Aliens))
	for i := range g.Aliens {
		baseX[i] = g.Aliens[i].X
	}

	// No movement before the first step tick.
	for i := 0; i < AlienStepEvery-1; i++ {
		g.Tick()
	}
	for i := range g.Aliens {
		if g.Aliens[i].X != baseX[i] {
			t.Fatalf("formation moved before tick %d: alien %d X=%d want %d", AlienStepEvery, i, g.Aliens[i].X, baseX[i])
		}
	}

	// First step: every living alien shifts horizontally by the same amount.
	g.Tick()
	dx := g.Aliens[0].X - baseX[0]
	if dx != AlienStepX && dx != -AlienStepX {
		t.Fatalf("formation step = %d px, want ±%d", dx, AlienStepX)
	}
	for i := range g.Aliens {
		if got := g.Aliens[i].X - baseX[i]; got != dx {
			t.Fatalf("alien %d moved %d px while others moved %d px", i, got, dx)
		}
	}
	dir := 1
	if dx < 0 {
		dir = -1
	}

	// Push the whole formation against the wall it is moving towards.
	if dir > 0 {
		maxRight := g.Aliens[0].X
		for _, a := range g.Aliens {
			if a.X > maxRight {
				maxRight = a.X
			}
		}
		shift := (Width - AlienW) - maxRight
		for i := range g.Aliens {
			g.Aliens[i].X += shift
		}
	} else {
		minLeft := g.Aliens[0].X
		for _, a := range g.Aliens {
			if a.X < minLeft {
				minLeft = a.X
			}
		}
		for i := range g.Aliens {
			g.Aliens[i].X -= minLeft
		}
	}

	xBefore := make([]int, len(g.Aliens))
	yBefore := make([]int, len(g.Aliens))
	for i := range g.Aliens {
		xBefore[i] = g.Aliens[i].X
		yBefore[i] = g.Aliens[i].Y
	}

	// Next step tick: instead of moving horizontally the formation drops and
	// reverses direction.
	for i := 0; i < AlienStepEvery; i++ {
		g.Tick()
	}
	for i := range g.Aliens {
		if g.Aliens[i].X != xBefore[i] {
			t.Fatalf("formation moved horizontally at the wall: alien %d X=%d want %d", i, g.Aliens[i].X, xBefore[i])
		}
		if got, want := g.Aliens[i].Y, yBefore[i]+AlienDropY; got != want {
			t.Fatalf("formation did not drop at the wall: alien %d Y=%d want %d", i, got, want)
		}
	}

	// The following step must go in the opposite direction.
	xAfterDrop := make([]int, len(g.Aliens))
	yAfterDrop := make([]int, len(g.Aliens))
	for i := range g.Aliens {
		xAfterDrop[i] = g.Aliens[i].X
		yAfterDrop[i] = g.Aliens[i].Y
	}
	for i := 0; i < AlienStepEvery; i++ {
		g.Tick()
	}
	for i := range g.Aliens {
		if got, want := g.Aliens[i].X-xAfterDrop[i], -dir*AlienStepX; got != want {
			t.Fatalf("formation did not reverse at the wall: alien %d step=%d want %d", i, got, want)
		}
		if g.Aliens[i].Y != yAfterDrop[i] {
			t.Fatalf("unexpected drop after reversal: alien %d Y=%d want %d", i, g.Aliens[i].Y, yAfterDrop[i])
		}
	}
}

func TestAlienFiresFromLowestInColumnRoundRobin(t *testing.T) {
	g := New()

	// First shot after AlienFireEvery ticks, from column 0.
	for i := 0; i < AlienFireEvery; i++ {
		g.Tick()
	}
	if got := len(g.AlienBullets); got != 1 {
		t.Fatalf("AlienBullets after %d ticks = %d, want 1", AlienFireEvery, got)
	}
	src0 := lowestLivingInColumn(t, g, 0)
	want0 := Bullet{
		X: src0.X + (AlienW-AlienBulletW)/2,
		Y: src0.Y + AlienH,
		W: AlienBulletW,
		H: AlienBulletH,
	}
	if !hasBullet(g.AlienBullets, want0) {
		t.Fatalf("no alien bullet from the lowest alien in column 0: have %+v, want %+v", g.AlienBullets, want0)
	}

	// Second shot after another AlienFireEvery ticks, round-robin to column 1.
	for i := 0; i < AlienFireEvery; i++ {
		g.Tick()
	}
	if got := len(g.AlienBullets); got != 2 {
		t.Fatalf("AlienBullets after %d ticks = %d, want 2", 2*AlienFireEvery, got)
	}
	src1 := lowestLivingInColumn(t, g, 1)
	want1 := Bullet{
		X: src1.X + (AlienW-AlienBulletW)/2,
		Y: src1.Y + AlienH,
		W: AlienBulletW,
		H: AlienBulletH,
	}
	if !hasBullet(g.AlienBullets, want1) {
		t.Fatalf("second alien bullet is not from the lowest alien in column 1: have %+v, want %+v", g.AlienBullets, want1)
	}
}

func TestSnapshotFiltersAndCopies(t *testing.T) {
	g := New()
	dead := alienIndex(t, g, 0, 0)
	g.Aliens[dead].Alive = false

	snap := g.Snapshot()
	if got, want := len(snap.Aliens), AliensRows*AliensCols-1; got != want {
		t.Fatalf("snapshot alien count = %d, want %d (dead filtered)", got, want)
	}
	for _, av := range snap.Aliens {
		if av.X == AlienStartX && av.Y == AlienStartY {
			t.Errorf("destroyed alien at (%d,%d) is still in the snapshot", AlienStartX, AlienStartY)
		}
	}

	// Mutating the snapshot must not mutate the game.
	snap.Aliens[0].X = -12345
	snap2 := g.Snapshot()
	for _, av := range snap2.Aliens {
		if av.X == -12345 {
			t.Fatal("mutating Snapshot().Aliens leaked into the game state")
		}
	}
	for _, a := range g.Aliens {
		if a.X == -12345 {
			t.Fatal("mutating Snapshot().Aliens changed a game alien")
		}
	}

	// Same for bullets.
	g.Shoot()
	bulletSnap := g.Snapshot()
	if got := len(bulletSnap.PlayerBullets); got != 1 {
		t.Fatalf("snapshot player bullet count = %d, want 1", got)
	}
	originalX := bulletSnap.PlayerBullets[0].X
	bulletSnap.PlayerBullets[0].X = -999
	bulletSnap2 := g.Snapshot()
	if got, want := bulletSnap2.PlayerBullets[0].X, originalX; got != want {
		t.Fatalf("mutating Snapshot().PlayerBullets leaked into the game state: X=%d want %d", got, want)
	}
	if g.PlayerBullets[0].X != originalX {
		t.Fatalf("game bullet X changed via snapshot: %d want %d", g.PlayerBullets[0].X, originalX)
	}

	// Snapshot.Playing reflects the status.
	g.Status = StatusWon
	if g.Snapshot().Playing() {
		t.Error("Snapshot().Playing() = true for a won game")
	}
}
