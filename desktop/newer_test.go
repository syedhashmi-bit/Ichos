package main

import "testing"

func TestNewer(t *testing.T) {
	for _, c := range []struct {
		a, b string
		want bool
	}{{"1.0.1", "1.0.0", true}, {"1.0.10", "1.0.9", true}, {"1.1", "1.0.9", true}, {"1.0.1", "1.0.1", false}, {"1.0.0", "1.0.1", false}, {"1.0", "1.0.0", false}} {
		if newer(c.a, c.b) != c.want {
			t.Error(c)
		}
	}
}
