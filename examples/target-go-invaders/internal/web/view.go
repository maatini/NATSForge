package web

import (
	"strconv"

	"example.com/invaders/internal/game"
)

// actorView is a rectangle already converted to percentages of the board, so
// the HTML scales with the viewport.
type actorView struct {
	Left   float64
	Top    float64
	Width  float64
	Height float64
}

// boardView is the data the board fragment renders.
type boardView struct {
	Score  int
	Lives  int
	Status game.Status

	Player        actorView
	Aliens        []actorView
	PlayerBullets []actorView
	AlienBullets  []actorView

	Overlay bool
	Title   string
	Message string
}

func buildBoardView(s game.State) boardView {
	width, height := s.Width, s.Height
	if width <= 0 {
		width = 1
	}
	if height <= 0 {
		height = 1
	}

	view := boardView{
		Score:  s.Score,
		Lives:  s.Lives,
		Status: s.Status,
		Player: toActor(s.Player, width, height),
	}
	for _, alien := range s.Aliens {
		if alien.Alive {
			view.Aliens = append(view.Aliens, toActor(alien.Rect, width, height))
		}
	}
	for _, bullet := range s.PlayerBullets {
		view.PlayerBullets = append(view.PlayerBullets, toActor(bullet, width, height))
	}
	for _, bullet := range s.AlienBullets {
		view.AlienBullets = append(view.AlienBullets, toActor(bullet, width, height))
	}

	switch s.Status {
	case game.GameOver:
		view.Overlay = true
		view.Title = "Game Over"
		view.Message = "Dein Schiff wurde zerstört."
	case game.Won:
		view.Overlay = true
		view.Title = "Gewonnen!"
		view.Message = "Alle Aliens sind besiegt."
	}
	return view
}

func toActor(r game.Rect, boardWidth, boardHeight float64) actorView {
	return actorView{
		Left:   r.X / boardWidth * 100,
		Top:    r.Y / boardHeight * 100,
		Width:  r.W / boardWidth * 100,
		Height: r.H / boardHeight * 100,
	}
}

func formatPercent(v float64) string {
	return strconv.FormatFloat(v, 'f', 2, 64)
}
