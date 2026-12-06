package add

import "testing"

// TestAdd covers the required case Add(2, 3) == 5 plus edge cases for
// signed integers (zero, negatives, identity and commutativity).
func TestAdd(t *testing.T) {
	maxInt := int(^uint(0) >> 1)
	minInt := -maxInt - 1

	tests := []struct {
		name string
		a    int
		b    int
		want int
	}{
		{"ticket example", 2, 3, 5},
		{"commutative", 3, 2, 5},
		{"both zero", 0, 0, 0},
		{"left zero identity", 0, 42, 42},
		{"right zero identity", 42, 0, 42},
		{"negative and positive", -2, 5, 3},
		{"both negative", -2, -3, -5},
		{"negative plus positive cancels", -7, 7, 0},
		{"large positive values", 1000000, 2000000, 3000000},
		{"large negative values", -1000000, -2000000, -3000000},
		{"maxint minus one plus one", maxInt - 1, 1, maxInt},
		{"minint plus one", minInt, 1, minInt + 1},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := Add(tc.a, tc.b); got != tc.want {
				t.Errorf("Add(%d, %d) = %d, want %d", tc.a, tc.b, got, tc.want)
			}
		})
	}
}
