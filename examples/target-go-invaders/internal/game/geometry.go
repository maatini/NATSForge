package game

// Rect is an axis-aligned rectangle in logical board units. X and Y are the
// top-left corner; W and H are the extents. The coordinate system has its
// origin in the top-left of the board, so Y grows downwards.
type Rect struct {
	X, Y, W, H float64
}

// Overlaps reports whether two rectangles intersect with positive area.
// Rectangles that merely touch along an edge are not considered overlapping.
func Overlaps(a, b Rect) bool {
	return a.X < b.X+b.W && b.X < a.X+a.W &&
		a.Y < b.Y+b.H && b.Y < a.Y+a.H
}
