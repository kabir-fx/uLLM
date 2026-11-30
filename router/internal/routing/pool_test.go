package routing

import (
	"sync"
	"testing"
	"time"
)

func up(addrs ...string) *Pool {
	p := NewPool(addrs, DefaultBreaker)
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
	p := NewPool([]string{"a"}, DefaultBreaker)
	if _, ok := p.Pick(nil); ok {
		t.Fatal("picked a replica no check has passed")
	}
}

func TestAnEmptyPoolPicksNothing(t *testing.T) {
	if _, ok := NewPool(nil, DefaultBreaker).Pick(nil); ok {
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

var testBreaker = Breaker{Failures: 3, Cooldown: 10 * time.Second}

type clock struct{ t time.Time }

func (c *clock) advance(d time.Duration) { c.t = c.t.Add(d) }

// tripped is a pool of one healthy replica on a fake clock whose breaker has just opened.
func tripped(t *testing.T) (*Pool, *Replica, *clock) {
	t.Helper()
	c := &clock{t: time.Unix(0, 0)}
	p := NewPool([]string{"a"}, testBreaker)
	p.now = func() time.Time { return c.t }
	r := p.Replicas()[0]
	r.SetHealthy(true)
	for range testBreaker.Failures {
		l, ok := p.Pick(nil)
		if !ok {
			t.Fatal("refused before it opened")
		}
		l.Done(Failed)
	}
	if r.Breaker() != Open {
		t.Fatalf("breaker %v after %d failures, want open", r.Breaker(), testBreaker.Failures)
	}
	return p, r, c
}

func TestTheBreakerOpensAfterConsecutiveFailures(t *testing.T) {
	p, _, _ := tripped(t)
	if _, ok := p.Pick(nil); ok {
		t.Fatal("an open breaker let a request through")
	}
}

func TestASuccessResetsTheFailureCount(t *testing.T) {
	p := NewPool([]string{"a"}, testBreaker)
	p.Replicas()[0].SetHealthy(true)
	for _, o := range []Outcome{Failed, Failed, Succeeded, Failed, NoVerdict, Failed} {
		l, ok := p.Pick(nil)
		if !ok {
			t.Fatal("refused")
		}
		l.Done(o)
	}
	if b := p.Replicas()[0].Breaker(); b != Closed {
		t.Fatalf("breaker %v after 2 failures since the success, want closed", b)
	}
	l, _ := p.Pick(nil)
	l.Done(Failed)
	if b := p.Replicas()[0].Breaker(); b != Open {
		t.Fatalf("breaker %v after 3 failures since the success, want open", b)
	}
}

func TestAfterTheCooldownOneTrialGoesThrough(t *testing.T) {
	p, r, c := tripped(t)
	c.advance(testBreaker.Cooldown - time.Nanosecond)
	if _, ok := p.Pick(nil); ok {
		t.Fatal("a trial before the cooldown ended")
	}
	c.advance(time.Nanosecond)
	trial, ok := p.Pick(nil)
	if !ok || r.Breaker() != HalfOpen {
		t.Fatalf("no trial after the cooldown: %v, breaker %v", ok, r.Breaker())
	}
	if _, ok := p.Pick(nil); ok {
		t.Fatal("a second request while the trial is out")
	}
	trial.Done(Succeeded)
	if r.Breaker() != Closed {
		t.Fatalf("breaker %v after the trial succeeded, want closed", r.Breaker())
	}
	for range testBreaker.Failures - 1 {
		l, _ := p.Pick(nil)
		l.Done(Failed)
	}
	if r.Breaker() != Closed {
		t.Fatal("the count did not restart when the breaker closed")
	}
}

func TestAFailedTrialOpensTheBreakerForAnotherCooldown(t *testing.T) {
	p, r, c := tripped(t)
	c.advance(testBreaker.Cooldown + time.Hour)
	trial, _ := p.Pick(nil)
	trial.Done(Failed)
	if r.Breaker() != Open {
		t.Fatalf("breaker %v after the trial failed, want open", r.Breaker())
	}
	c.advance(testBreaker.Cooldown - time.Nanosecond)
	if _, ok := p.Pick(nil); ok {
		t.Fatal("the cooldown did not restart at the failed trial")
	}
	c.advance(time.Nanosecond)
	if _, ok := p.Pick(nil); !ok {
		t.Fatal("no second trial")
	}
}

func TestATrialWithNoVerdictFreesTheTrial(t *testing.T) {
	p, r, c := tripped(t)
	c.advance(testBreaker.Cooldown)
	trial, _ := p.Pick(nil)
	trial.Done(NoVerdict)
	if r.Breaker() != HalfOpen {
		t.Fatalf("breaker %v after a trial with no verdict, want half-open", r.Breaker())
	}
	next, ok := p.Pick(nil)
	if !ok {
		t.Fatal("the trial was not freed")
	}
	next.Done(Succeeded)
	if r.Breaker() != Closed {
		t.Fatalf("breaker %v, want closed", r.Breaker())
	}
}

func TestReportsFromBeforeTheBreakerOpenedAreDroppedUntilItCloses(t *testing.T) {
	c := &clock{t: time.Unix(0, 0)}
	p := NewPool([]string{"a"}, testBreaker)
	p.now = func() time.Time { return c.t }
	r := p.Replicas()[0]
	r.SetHealthy(true)
	var stale []Lease
	for range 3 {
		l, _ := p.Pick(nil)
		stale = append(stale, l)
	}
	for range testBreaker.Failures {
		l, _ := p.Pick(nil)
		l.Done(Failed)
	}
	stale[0].Done(Succeeded)
	if r.Breaker() != Open {
		t.Fatal("a stale success closed an open breaker")
	}
	c.advance(testBreaker.Cooldown)
	trial, _ := p.Pick(nil)
	stale[1].Done(Succeeded)
	if r.Breaker() != HalfOpen {
		t.Fatal("a stale success ended the half-open state")
	}
	if _, ok := p.Pick(nil); ok {
		t.Fatal("a stale report freed the trial")
	}
	trial.Done(Succeeded)
	// Closed again: every report counts, a stale one too.
	stale[2].Done(Failed)
	for range testBreaker.Failures - 1 {
		l, _ := p.Pick(nil)
		l.Done(Failed)
	}
	if r.Breaker() != Open {
		t.Fatal("a failure reported in closed was not counted")
	}
	if r.InFlight() != 0 {
		t.Fatalf("in flight %d", r.InFlight())
	}
}

func TestPickPassesOverARefusingBreakerToTheNextLeastLoaded(t *testing.T) {
	p := NewPool([]string{"a", "b"}, testBreaker)
	a, b := p.Replicas()[0], p.Replicas()[1]
	a.SetHealthy(true)
	for range testBreaker.Failures {
		l, _ := p.Pick(nil)
		l.Done(Failed)
	}
	b.SetHealthy(true)
	busy, _ := p.Pick(nil)
	if busy.Replica != b {
		t.Fatal("picked a replica whose breaker is open")
	}
	if l, ok := p.Pick(nil); !ok || l.Replica != b {
		t.Fatalf("got %v, %v: want b, though a holds fewer requests", l.Replica, ok)
	}
}

func TestADownReplicaTakesNoTrial(t *testing.T) {
	p, r, c := tripped(t)
	c.advance(testBreaker.Cooldown)
	r.SetHealthy(false)
	if _, ok := p.Pick(nil); ok {
		t.Fatal("picked a down replica")
	}
	if r.Breaker() != Open {
		t.Fatalf("breaker %v: a down replica claimed the trial", r.Breaker())
	}
}

func TestConcurrentLeasesLeaveNothingInFlight(t *testing.T) {
	p := NewPool([]string{"a", "b", "c"}, Breaker{Failures: 2, Cooldown: time.Microsecond})
	for _, r := range p.Replicas() {
		r.SetHealthy(true)
	}
	var wg sync.WaitGroup
	for g := range 8 {
		wg.Go(func() {
			for i := range 2000 {
				l, ok := p.Pick(nil)
				if !ok {
					continue
				}
				l.Done(Outcome((g + i) % 3))
			}
		})
	}
	wg.Wait()
	for _, r := range p.Replicas() {
		if r.InFlight() != 0 {
			t.Fatalf("%s: in flight %d", r.Addr, r.InFlight())
		}
	}
}
