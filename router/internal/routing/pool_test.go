package routing

import "testing"

func up(addrs ...string) *Pool {
	p := NewPool(addrs)
	for _, r := range p.Replicas() {
		r.SetHealthy(true)
	}
	return p
}

func TestPickGoesRoundRobinOverHealthyReplicas(t *testing.T) {
	p := up("a", "b", "c")
	var got []string
	for range 6 {
		r, ok := p.Pick(nil)
		if !ok {
			t.Fatal("no replica")
		}
		got = append(got, r.Addr)
	}
	want := []string{"a", "b", "c", "a", "b", "c"}
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("picks %v, want %v", got, want)
		}
	}
}

func TestPickSkipsADownReplica(t *testing.T) {
	p := up("a", "b", "c")
	p.Replicas()[1].SetHealthy(false)
	for range 4 {
		r, _ := p.Pick(nil)
		if r.Addr == "b" {
			t.Fatal("picked the down replica")
		}
	}
}

func TestPickSkipsTriedReplicas(t *testing.T) {
	p := up("a", "b")
	first, _ := p.Pick(nil)
	second, ok := p.Pick([]*Replica{first})
	if !ok || second == first {
		t.Fatalf("got %v, %v after trying %v", second, ok, first.Addr)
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

func TestInFlightCountsOpenRequests(t *testing.T) {
	r := up("a").Replicas()[0]
	done1, done2 := r.Begin(), r.Begin()
	if r.InFlight() != 2 {
		t.Fatalf("in flight %d, want 2", r.InFlight())
	}
	done1()
	done2()
	if r.InFlight() != 0 {
		t.Fatalf("in flight %d, want 0", r.InFlight())
	}
}

func TestPickSharesEvenlyAmongTheHealthyOnes(t *testing.T) {
	p := up("a", "b", "c")
	p.Replicas()[1].SetHealthy(false)
	count := map[string]int{}
	for range 6 {
		r, _ := p.Pick(nil)
		count[r.Addr]++
	}
	if count["a"] != 3 || count["c"] != 3 {
		t.Fatalf("picks %v, want a and c 3 times each", count)
	}
}
