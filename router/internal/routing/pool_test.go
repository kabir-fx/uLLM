package routing

import (
	"slices"
	"sync"
	"testing"
	"time"
)

func up(addrs ...string) *Pool {
	p := NewPool(addrs, DefaultBreaker, PrefixAware)
	for _, r := range p.Replicas() {
		r.SetHealthy(true)
	}
	return p
}

// pick picks and ends the lease at once, so every replica stays idle.
func pick(t *testing.T, p *Pool, tried ...*Replica) *Replica {
	t.Helper()
	l, ok := p.Pick(tried, nil)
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
		l, _ := p.Pick([]*Replica{p.Replicas()[1]}, nil)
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
	if _, ok := p.Pick([]*Replica{first, second}, nil); ok {
		t.Fatal("picked a replica that was tried")
	}
}

func TestANewReplicaIsDownUntilAPass(t *testing.T) {
	p := NewPool([]string{"a"}, DefaultBreaker, PrefixAware)
	if _, ok := p.Pick(nil, nil); ok {
		t.Fatal("picked a replica no check has passed")
	}
}

func TestAnEmptyPoolPicksNothing(t *testing.T) {
	if _, ok := NewPool(nil, DefaultBreaker, PrefixAware).Pick(nil, nil); ok {
		t.Fatal("picked from an empty pool")
	}
}

func TestALeaseCountsItsRequestUntilDone(t *testing.T) {
	p := up("a")
	l1, _ := p.Pick(nil, nil)
	l2, _ := p.Pick(nil, nil)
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
	p := NewPool([]string{"a"}, testBreaker, PrefixAware)
	p.now = func() time.Time { return c.t }
	r := p.Replicas()[0]
	r.SetHealthy(true)
	for range testBreaker.Failures {
		l, ok := p.Pick(nil, nil)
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
	if _, ok := p.Pick(nil, nil); ok {
		t.Fatal("an open breaker let a request through")
	}
}

func TestASuccessResetsTheFailureCount(t *testing.T) {
	p := NewPool([]string{"a"}, testBreaker, PrefixAware)
	p.Replicas()[0].SetHealthy(true)
	for _, o := range []Outcome{Failed, Failed, Succeeded, Failed, NoVerdict, Failed} {
		l, ok := p.Pick(nil, nil)
		if !ok {
			t.Fatal("refused")
		}
		l.Done(o)
	}
	if b := p.Replicas()[0].Breaker(); b != Closed {
		t.Fatalf("breaker %v after 2 failures since the success, want closed", b)
	}
	l, _ := p.Pick(nil, nil)
	l.Done(Failed)
	if b := p.Replicas()[0].Breaker(); b != Open {
		t.Fatalf("breaker %v after 3 failures since the success, want open", b)
	}
}

func TestAfterTheCooldownOneTrialGoesThrough(t *testing.T) {
	p, r, c := tripped(t)
	c.advance(testBreaker.Cooldown - time.Nanosecond)
	if _, ok := p.Pick(nil, nil); ok {
		t.Fatal("a trial before the cooldown ended")
	}
	c.advance(time.Nanosecond)
	trial, ok := p.Pick(nil, nil)
	if !ok || r.Breaker() != HalfOpen {
		t.Fatalf("no trial after the cooldown: %v, breaker %v", ok, r.Breaker())
	}
	if _, ok := p.Pick(nil, nil); ok {
		t.Fatal("a second request while the trial is out")
	}
	trial.Done(Succeeded)
	if r.Breaker() != Closed {
		t.Fatalf("breaker %v after the trial succeeded, want closed", r.Breaker())
	}
	for range testBreaker.Failures - 1 {
		l, _ := p.Pick(nil, nil)
		l.Done(Failed)
	}
	if r.Breaker() != Closed {
		t.Fatal("the count did not restart when the breaker closed")
	}
}

func TestAFailedTrialOpensTheBreakerForAnotherCooldown(t *testing.T) {
	p, r, c := tripped(t)
	c.advance(testBreaker.Cooldown + time.Hour)
	trial, _ := p.Pick(nil, nil)
	trial.Done(Failed)
	if r.Breaker() != Open {
		t.Fatalf("breaker %v after the trial failed, want open", r.Breaker())
	}
	c.advance(testBreaker.Cooldown - time.Nanosecond)
	if _, ok := p.Pick(nil, nil); ok {
		t.Fatal("the cooldown did not restart at the failed trial")
	}
	c.advance(time.Nanosecond)
	if _, ok := p.Pick(nil, nil); !ok {
		t.Fatal("no second trial")
	}
}

func TestATrialWithNoVerdictFreesTheTrial(t *testing.T) {
	p, r, c := tripped(t)
	c.advance(testBreaker.Cooldown)
	trial, _ := p.Pick(nil, nil)
	trial.Done(NoVerdict)
	if r.Breaker() != HalfOpen {
		t.Fatalf("breaker %v after a trial with no verdict, want half-open", r.Breaker())
	}
	next, ok := p.Pick(nil, nil)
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
	p := NewPool([]string{"a"}, testBreaker, PrefixAware)
	p.now = func() time.Time { return c.t }
	r := p.Replicas()[0]
	r.SetHealthy(true)
	var stale []Lease
	for range 3 {
		l, _ := p.Pick(nil, nil)
		stale = append(stale, l)
	}
	for range testBreaker.Failures {
		l, _ := p.Pick(nil, nil)
		l.Done(Failed)
	}
	stale[0].Done(Succeeded)
	if r.Breaker() != Open {
		t.Fatal("a stale success closed an open breaker")
	}
	c.advance(testBreaker.Cooldown)
	trial, _ := p.Pick(nil, nil)
	stale[1].Done(Succeeded)
	if r.Breaker() != HalfOpen {
		t.Fatal("a stale success ended the half-open state")
	}
	if _, ok := p.Pick(nil, nil); ok {
		t.Fatal("a stale report freed the trial")
	}
	trial.Done(Succeeded)
	// Closed again: every report counts, a stale one too.
	stale[2].Done(Failed)
	for range testBreaker.Failures - 1 {
		l, _ := p.Pick(nil, nil)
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
	p := NewPool([]string{"a", "b"}, testBreaker, PrefixAware)
	a, b := p.Replicas()[0], p.Replicas()[1]
	a.SetHealthy(true)
	for range testBreaker.Failures {
		l, _ := p.Pick(nil, nil)
		l.Done(Failed)
	}
	b.SetHealthy(true)
	busy, _ := p.Pick(nil, nil)
	if busy.Replica != b {
		t.Fatal("picked a replica whose breaker is open")
	}
	if l, ok := p.Pick(nil, nil); !ok || l.Replica != b {
		t.Fatalf("got %v, %v: want b, though a holds fewer requests", l.Replica, ok)
	}
}

func TestADownReplicaTakesNoTrial(t *testing.T) {
	p, r, c := tripped(t)
	c.advance(testBreaker.Cooldown)
	r.SetHealthy(false)
	if _, ok := p.Pick(nil, nil); ok {
		t.Fatal("picked a down replica")
	}
	if r.Breaker() != Open {
		t.Fatalf("breaker %v: a down replica claimed the trial", r.Breaker())
	}
}

func TestConcurrentLeasesLeaveNothingInFlight(t *testing.T) {
	p := NewPool([]string{"a", "b", "c"}, Breaker{Failures: 2, Cooldown: time.Microsecond}, PrefixAware)
	for _, r := range p.Replicas() {
		r.SetHealthy(true)
	}
	var wg sync.WaitGroup
	for g := range 8 {
		wg.Go(func() {
			for i := range 2000 {
				l, ok := p.Pick(nil, nil)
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

func ownerOf(p *Pool, key uint64) *Replica {
	p.mu.Lock()
	defer p.mu.Unlock()
	if e, ok := p.owners[key]; ok {
		return e.Value.(*owned).replica
	}
	return nil
}

// hold opens n requests on r and leaves them open.
func hold(t *testing.T, p *Pool, r *Replica, n int) []Lease {
	t.Helper()
	others := slices.DeleteFunc(slices.Clone(p.Replicas()), func(o *Replica) bool { return o == r })
	var held []Lease
	for range n {
		l, ok := p.Pick(others, nil)
		if !ok || l.Replica != r {
			t.Fatalf("could not hold a request on %s", r.Addr)
		}
		held = append(held, l)
	}
	return held
}

func TestTheOwnerOfTheLongestPrefixTakesTheRequest(t *testing.T) {
	p := up("a", "b")
	a, b := p.Replicas()[0], p.Replicas()[1]
	p.record([]uint64{1}, a)
	p.record([]uint64{2}, b)
	l, ok := p.Pick(nil, []uint64{1, 2, 3})
	if !ok || l.Replica != b || l.Rule != ByPrefix || l.Matched != 2 {
		t.Fatalf("got %v by rule %d matching %d, want b, the owner of the 2-message prefix", l.Replica.Addr, l.Rule, l.Matched)
	}
	l.Done(Succeeded)
	for _, key := range []uint64{1, 2, 3} {
		if ownerOf(p, key) != b {
			t.Fatalf("key %d not recorded against b", key)
		}
	}
}

func TestAnOwnerThatCannotTakeTheRequestFallsBackToLeastLoad(t *testing.T) {
	for _, tc := range []struct {
		name     string
		setup    func(t *testing.T, p *Pool, a *Replica) (tried []*Replica)
		byPrefix bool
	}{
		{"usable, with one more request than b", func(t *testing.T, p *Pool, a *Replica) []*Replica {
			hold(t, p, a, 1)
			return nil
		}, true},
		{"down", func(t *testing.T, p *Pool, a *Replica) []*Replica {
			a.SetHealthy(false)
			return nil
		}, false},
		{"tried", func(t *testing.T, p *Pool, a *Replica) []*Replica { return []*Replica{a} }, false},
		{"refused by its breaker", func(t *testing.T, p *Pool, a *Replica) []*Replica {
			a.state, a.openedAt = Open, p.now()
			return nil
		}, false},
		{"overloaded", func(t *testing.T, p *Pool, a *Replica) []*Replica {
			hold(t, p, a, PrefixSlack)
			return nil
		}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p := up("a", "b")
			a, b := p.Replicas()[0], p.Replicas()[1]
			p.record([]uint64{1, 2}, a)
			l, ok := p.Pick(tc.setup(t, p, a), []uint64{1, 2, 3})
			want, rule, matched := b, ByLeastLoad, 0
			if tc.byPrefix {
				want, rule, matched = a, ByPrefix, 2
			}
			if !ok || l.Replica != want || l.Rule != rule || l.Matched != matched {
				t.Fatalf("got %v by rule %d matching %d, want %s by rule %d matching %d",
					l.Replica, l.Rule, l.Matched, want.Addr, rule, matched)
			}
			for _, key := range []uint64{1, 2, 3} {
				if ownerOf(p, key) != want {
					t.Fatalf("key %d not recorded against the chosen %s", key, want.Addr)
				}
			}
		})
	}
}

func TestTheOverloadBoundIsExact(t *testing.T) {
	p := up("a", "b")
	a, b := p.Replicas()[0], p.Replicas()[1]
	hold(t, p, b, 1)
	p.record([]uint64{1}, a)
	hold(t, p, a, 1+PrefixSlack-1)
	if l, _ := p.Pick(nil, []uint64{1}); l.Replica != a || l.Rule != ByPrefix {
		t.Fatalf("an owner %d above the least went to %s", PrefixSlack-1, l.Replica.Addr)
	}
	if l, _ := p.Pick(nil, []uint64{1}); l.Replica != b || l.Rule != ByLeastLoad {
		t.Fatalf("an owner %d above the least kept the request", PrefixSlack)
	}
}

func TestTheTableEvictsTheLeastRecentlyRecordedKey(t *testing.T) {
	p := up("a")
	p.entries = 3
	for _, prefix := range [][]uint64{{1, 2, 3}, {1}, {4}} {
		l, _ := p.Pick(nil, prefix)
		l.Done(Succeeded)
	}
	for key, kept := range map[uint64]bool{1: true, 2: false, 3: true, 4: true} {
		if (ownerOf(p, key) != nil) != kept {
			t.Fatalf("key %d kept %v, want %v", key, !kept, kept)
		}
	}
	p.record([]uint64{5, 6, 7, 8}, p.Replicas()[0])
	if ownerOf(p, 5) != nil || ownerOf(p, 8) == nil || p.recent.Len() != 3 || len(p.owners) != 3 {
		t.Fatalf("a request longer than the table kept %d keys, key 8 owned by %v", len(p.owners), ownerOf(p, 8))
	}
}

func TestConcurrentPicksOnSharedKeys(t *testing.T) {
	p := NewPool([]string{"a", "b", "c"}, Breaker{Failures: 2, Cooldown: time.Microsecond}, PrefixAware)
	for _, r := range p.Replicas() {
		r.SetHealthy(true)
	}
	p.entries = 8
	var wg sync.WaitGroup
	for g := range 8 {
		wg.Go(func() {
			for i := range 2000 {
				prefix := []uint64{uint64(i % 3), uint64(10 + i%5), uint64(100 + (g+i)%7)}[:1+(g+i)%3]
				l, ok := p.Pick(nil, prefix)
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
	if len(p.owners) != p.recent.Len() || len(p.owners) > p.entries {
		t.Fatalf("table holds %d keys and %d list entries, cap %d", len(p.owners), p.recent.Len(), p.entries)
	}
	for e := p.recent.Front(); e != nil; e = e.Next() {
		if p.owners[e.Value.(*owned).key] != e {
			t.Fatalf("key %d: the map and the list disagree", e.Value.(*owned).key)
		}
	}
}

func upRoundRobin(addrs ...string) *Pool {
	p := NewPool(addrs, DefaultBreaker, RoundRobin)
	for _, r := range p.Replicas() {
		r.SetHealthy(true)
	}
	return p
}

func TestRoundRobinTakesTurnsWhateverTheLoad(t *testing.T) {
	p := upRoundRobin("a", "b", "c")
	p.Replicas()[0].inFlight.Add(10)
	var got []string
	for range 6 {
		l, ok := p.Pick(nil, nil)
		if !ok || l.Rule != ByRoundRobin || l.Matched != 0 {
			t.Fatalf("got %+v, %v: want a round-robin lease", l, ok)
		}
		got = append(got, l.Replica.Addr)
	}
	if want := []string{"a", "b", "c", "a", "b", "c"}; !slices.Equal(got, want) {
		t.Fatalf("picks %v, want %v", got, want)
	}
}

func TestRoundRobinNeitherReadsNorRecordsPrefixes(t *testing.T) {
	p := upRoundRobin("a", "b")
	a := p.Replicas()[0]
	p.record([]uint64{1}, a)
	if l, _ := p.Pick(nil, nil); l.Replica != a {
		t.Fatal("the first pick went past a")
	}
	if l, _ := p.Pick(nil, []uint64{1, 2}); l.Replica == a || l.Rule != ByRoundRobin {
		t.Fatalf("got %s by rule %d: the owner of the prefix took its turn out of order", l.Replica.Addr, l.Rule)
	}
	if ownerOf(p, 2) != nil || ownerOf(p, 1) != a {
		t.Fatal("round robin recorded a key")
	}
}

func TestRoundRobinSkipsDownTriedAndRefusingReplicas(t *testing.T) {
	for _, tc := range []struct {
		name  string
		setup func(p *Pool, b *Replica) (tried []*Replica)
	}{
		{"down", func(p *Pool, b *Replica) []*Replica { b.SetHealthy(false); return nil }},
		{"tried", func(p *Pool, b *Replica) []*Replica { return []*Replica{b} }},
		{"refused by its breaker", func(p *Pool, b *Replica) []*Replica {
			b.state, b.openedAt = Open, p.now()
			return nil
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p := upRoundRobin("a", "b", "c")
			tried := tc.setup(p, p.Replicas()[1])
			for range 4 {
				l, ok := p.Pick(tried, nil)
				if !ok || l.Replica.Addr == "b" {
					t.Fatalf("got %v, %v: want a or c", l.Replica, ok)
				}
			}
		})
	}
}

func TestEachPolicyHasOneName(t *testing.T) {
	for _, want := range []Policy{PrefixAware, RoundRobin} {
		if got, err := ParsePolicy(want.String()); err != nil || got != want {
			t.Fatalf("ParsePolicy(%q) = %v, %v", want, got, err)
		}
	}
	if _, err := ParsePolicy("least-load"); err == nil {
		t.Fatal("parsed a policy that does not exist")
	}
}
