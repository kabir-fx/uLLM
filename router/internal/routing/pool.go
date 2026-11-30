// Package routing owns the replicas the router can send to and chooses among them
// (decisions 0045 and 0046).
package routing

import (
	"cmp"
	"slices"
	"sync"
	"sync/atomic"
	"time"
)

// Breaker is R3's circuit breaker, one per replica.
type Breaker struct {
	Failures int           // consecutive failures that open it
	Cooldown time.Duration // open, before one trial is let through
}

var DefaultBreaker = Breaker{Failures: 5, Cooldown: 10 * time.Second}

// State is a breaker's state. Its value is the breaker-state gauge's.
type State int

const (
	Closed State = iota
	HalfOpen
	Open
)

func (s State) String() string { return [...]string{"closed", "half-open", "open"}[s] }

// Outcome is what one attempt says about the health of its replica.
type Outcome int

const (
	NoVerdict Outcome = iota // the reply says nothing of the engine thread (decision 0046 item 4)
	Succeeded
	Failed
)

// Replica is one engine process. Only the health loop writes its health flag; only Pick
// and Lease.Done change its breaker.
type Replica struct {
	Addr     string
	healthy  atomic.Bool
	inFlight atomic.Int64

	mu       sync.Mutex
	state    State
	failures int       // in a row, while closed
	openedAt time.Time // while open
	trialOut bool      // while half-open
}

func (r *Replica) Healthy() bool { return r.healthy.Load() }

func (r *Replica) SetHealthy(ok bool) { r.healthy.Store(ok) }

func (r *Replica) InFlight() int64 { return r.inFlight.Load() }

func (r *Replica) Breaker() State {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.state
}

// admit asks r's breaker for one request, and claims the trial when it lets one through.
func (r *Replica) admit(b Breaker, now time.Time) (trial, ok bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	switch {
	case r.state == Closed:
		return false, true
	case r.state == Open && now.Sub(r.openedAt) < b.Cooldown, r.state == HalfOpen && r.trialOut:
		return false, false
	default:
		r.state, r.trialOut = HalfOpen, true
		return true, true
	}
}

// report gives r's breaker one outcome. Only the trial's counts while the breaker is not closed.
func (r *Replica) report(trial bool, o Outcome, b Breaker, now time.Time) {
	r.mu.Lock()
	defer r.mu.Unlock()
	switch {
	case trial:
		r.trialOut = false
		switch o {
		case Succeeded:
			r.state, r.failures = Closed, 0
		case Failed:
			r.state, r.openedAt = Open, now
		}
	case r.state == Closed && o == Succeeded:
		r.failures = 0
	case r.state == Closed && o == Failed:
		if r.failures++; r.failures >= b.Failures {
			r.state, r.openedAt = Open, now
		}
	}
}

// Lease is one attempt on Replica, open from Pick until Done.
type Lease struct {
	Replica *Replica
	trial   bool
	pool    *Pool
}

// Done ends the attempt with its outcome. Call it exactly once per lease.
func (l Lease) Done(o Outcome) {
	l.Replica.report(l.trial, o, l.pool.breaker, l.pool.now())
	l.Replica.inFlight.Add(-1)
}

// Pool is the fixed set of replicas. A replica starts down until a health check passes.
type Pool struct {
	replicas []*Replica
	next     atomic.Uint64
	breaker  Breaker
	now      func() time.Time
}

func NewPool(addrs []string, b Breaker) *Pool {
	p := &Pool{breaker: b, now: time.Now}
	for _, a := range addrs {
		p.replicas = append(p.replicas, &Replica{Addr: a})
	}
	return p
}

func (p *Pool) Replicas() []*Replica { return p.replicas }

// Pick leases the healthy replica not in tried with the fewest open requests whose breaker
// admits it, or returns false when none is left. Ties take turns: each call starts one
// candidate later. The count is an estimate: two concurrent picks may both see the same minimum.
func (p *Pool) Pick(tried []*Replica) (Lease, bool) {
	type candidate struct {
		r    *Replica
		load int64
	}
	var open []candidate
	for _, r := range p.replicas {
		if r.Healthy() && !slices.Contains(tried, r) {
			open = append(open, candidate{r, r.InFlight()})
		}
	}
	if len(open) == 0 {
		return Lease{}, false
	}
	start := int((p.next.Add(1) - 1) % uint64(len(open)))
	open = slices.Concat(open[start:], open[:start])
	slices.SortStableFunc(open, func(a, b candidate) int { return cmp.Compare(a.load, b.load) })
	now := p.now()
	for _, c := range open {
		if trial, ok := c.r.admit(p.breaker, now); ok {
			c.r.inFlight.Add(1)
			return Lease{Replica: c.r, trial: trial, pool: p}, true
		}
	}
	return Lease{}, false
}
