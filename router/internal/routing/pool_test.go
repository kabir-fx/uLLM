package routing

import "testing"

func up(addrs ...string) *Pool {
	p := NewPool(addrs)
	for _, r := range p.Replicas() {
		r.SetHealthy(true)
	}
	return p
}

// pick picks and ends the lease at once, so every replica stays idle.
func pick(t *testing.T, p *Pool, tried ...*Replica) *Replica {
	t.Helper()
	l, ok := p.Pick(tried)
	if !ok {
		t.Fatal("no replica")
	}
	l.Done(Succeeded)
	return l.Replica
}

func TestIdleReplicasTakeTurns(t *testing.T) {
	p := up("a", "b", "c")
	var got []string
	for range 6 {
		got = append(got, pick(t, p).Addr)
	}
	want := []string{"a", "b", "c", "a", "b", "c"}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("picks %v, want %v", got, want)
		}
	}
}

func TestPickTakesTheReplicaWithTheFewestOpenRequests(t *testing.T) {
	p := up("a", "b", "c")
	var held []Lease
	for range 2 {
		l, _ := p.Pick([]*Replica{p.Replicas()[1]})
		held = append(held, l)
	}
	// a and c hold one open request each, b none.
	for range 3 {
		if r := pick(t, p); r.Addr != "b" {
			t.Fatalf("picked %s with in flight %d, b holds %d", r.Addr, r.InFlight(), p.Replicas()[1].InFlight())
		}
	}
	for _, l := range held {
		l.Done(Succeeded)
	}
}

func TestPickSkipsADownReplica(t *testing.T) {
	p := up("a", "b", "c")
	p.Replicas()[1].SetHealthy(false)
	for range 4 {
		if pick(t, p).Addr == "b" {
			t.Fatal("picked the down replica")
		}
	}
}

func TestPickSkipsTriedReplicas(t *testing.T) {
	p := up("a", "b")
	first := pick(t, p)
	second := pick(t, p, first)
	if second == first {
		t.Fatalf("picked %v again", first.Addr)
	}
	if _, ok := p.Pick([]*Replica{first, second}); ok {
		t.Fatal("picked a replica that was tried")
	}
}

func TestANewReplicaIsDownUntilAPass(t *testing.T) {
	p := NewPool([]string{"a"})
	if _, ok := p.Pick(nil); ok {
		t.Fatal("picked a replica no check has passed")
	}
}

func TestAnEmptyPoolPicksNothing(t *testing.T) {
	if _, ok := NewPool(nil).Pick(nil); ok {
		t.Fatal("picked from an empty pool")
	}
}

func TestALeaseCountsItsRequestUntilDone(t *testing.T) {
	p := up("a")
	l1, _ := p.Pick(nil)
	l2, _ := p.Pick(nil)
	r := p.Replicas()[0]
	if r.InFlight() != 2 {
		t.Fatalf("in flight %d, want 2", r.InFlight())
	}
	l1.Done(Succeeded)
	l2.Done(NoVerdict)
	if r.InFlight() != 0 {
		t.Fatalf("in flight %d, want 0", r.InFlight())
	}
}

func TestIdleHealthyOnesShareEvenly(t *testing.T) {
	p := up("a", "b", "c")
	p.Replicas()[1].SetHealthy(false)
	count := map[string]int{}
	for range 6 {
		count[pick(t, p).Addr]++
	}
	if count["a"] != 3 || count["c"] != 3 {
		t.Fatalf("picks %v, want a and c 3 times each", count)
	}
}
