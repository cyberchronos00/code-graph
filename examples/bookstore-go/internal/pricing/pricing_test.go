package pricing

import "testing"

func TestLineTotal(t *testing.T) {
	if LineTotal(10, 2) != 20 {
		t.Fatal("total")
	}
}
