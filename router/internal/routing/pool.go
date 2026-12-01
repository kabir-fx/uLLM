// Package routing owns the replicas the router can send to and chooses among them
// (decisions 0045, 0046 and 0048).
package routing

import (
	"cmp"
	"container/list"
	"fmt"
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

// Rule is the rule that chose a lease's replica.
type Rule int

const (
	ByLeastLoad Rule = iota
	ByPrefix
	ByRoundRobin
	Rules // the number of rules
)

// Policy is how a Pool picks among the replicas that can take a request.
type Policy int

const (
	PrefixAware Policy = iota // the owner of the longest prefix, else least load (decision 0048)
	RoundRobin                // each in turn, blind to load and prefixes: M5-T6's baseline (decision 0053)
)

var policyNames = [...]string{PrefixAware: "prefix", RoundRobin: "round-robin"}

func (p Policy) String() string { return policyNames[p] }

// ParsePolicy reads a policy's name.
func ParsePolicy(name string) (Policy, error) {
	for p, n := range policyNames {
		if n == name {
			return Policy(p), nil
		}
	}
	return 0, fmt.Errorf("%q is not a policy: prefix or round-robin", name)
}

// Lease is one attempt on Replica, open from Pick until Done.
type Lease struct {
	Replica *Replica
	Rule    Rule
	Matched int // with ByPrefix, the messages of the request its owner holds; else 0
	trial   bool
	pool    *Pool
}

// Done ends the attempt with its outcome. Call it exactly once per lease.
func (l Lease) Done(o Outcome) {
	l.Replica.report(l.trial, o, l.pool.breaker, l.pool.now())
	l.Replica.inFlight.Add(-1)
}

// PrefixSlack is how many more open requests than the least-loaded candidate make a
// prefix's owner overloaded (decision 0048). M5-T6 measures it.
const PrefixSlack = 4

// PrefixEntries caps the prefix table, the least recently recorded key evicted first.
const PrefixEntries = 1 << 16

// Pool is the fixed set of replicas. A replica starts down until a health check passes.
type Pool struct {
	replicas []*Replica
	next     atomic.Uint64
	breaker  Breaker
	policy   Policy
	now      func() time.Time

	mu      sync.Mutex
	owners  map[uint64]*list.Element // of *owned
	recent  *list.List               // front: the most recently recorded key
	entries int
}

type owned struct {
	key     uint64
	replica *Replica
}

func NewPool(addrs []string, b Breaker, policy Policy) *Pool {
	p := &Pool{breaker: b, policy: policy, now: time.Now, owners: map[uint64]*list.Element{}, recent: list.New(), entries: PrefixEntries}
	for _, a := range addrs {
		p.replicas = append(p.replicas, &Replica{Addr: a})
	}
	return p
}

func (p *Pool) Replicas() []*Replica { return p.replicas }

// Pick leases a healthy replica not in tried whose breaker admits it, or returns false when
// none is left. Under RoundRobin, each call starts one candidate later and takes the first
// whose breaker admits it. Under PrefixAware, prefix holds the request's prefix keys,
// shortest first (decision 0048): the owner of the longest one in the table takes the request
// if it is healthy, not tried, not overloaded, and its breaker admits it. Otherwise the
// replica with the fewest open requests takes it, ties taking turns as under RoundRobin.
// Every key is then recorded against the chosen replica. The counts are an estimate: two
// concurrent picks may both see the same minimum.
func (p *Pool) Pick(tried []*Replica, prefix []uint64) (Lease, bool) {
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
	now := p.now()
	if p.policy == RoundRobin {
		for _, c := range open {
			if trial, ok := c.r.admit(p.breaker, now); ok {
				return p.lease(c.r, trial, ByRoundRobin, 0, nil), true
			}
		}
		return Lease{}, false
	}
	slices.SortStableFunc(open, func(a, b candidate) int { return cmp.Compare(a.load, b.load) })
	owner, matched := p.owner(prefix)
	i := slices.IndexFunc(open, func(c candidate) bool { return c.r == owner })
	if i >= 0 && open[i].load < open[0].load+PrefixSlack {
		if trial, ok := owner.admit(p.breaker, now); ok {
			return p.lease(owner, trial, ByPrefix, matched, prefix), true
		}
	}
	for _, c := range open {
		if trial, ok := c.r.admit(p.breaker, now); ok {
			return p.lease(c.r, trial, ByLeastLoad, 0, prefix), true
		}
	}
	return Lease{}, false
}

// lease leases r. matched is the length of the prefix that chose r, 0 when least load did.
func (p *Pool) lease(r *Replica, trial bool, rule Rule, matched int, prefix []uint64) Lease {
	r.inFlight.Add(1)
	p.record(prefix, r)
	return Lease{Replica: r, Rule: rule, Matched: matched, trial: trial, pool: p}
}

// owner is the replica recorded for the longest prefix in the table and that prefix's
// length in keys, or nil and 0.
func (p *Pool) owner(prefix []uint64) (*Replica, int) {
	p.mu.Lock()
	defer p.mu.Unlock()
	for i, key := range slices.Backward(prefix) {
		if e, ok := p.owners[key]; ok {
			return e.Value.(*owned).replica, i + 1
		}
	}
	return nil, 0
}

// record makes r the owner of every key, the longest prefix the most recent.
func (p *Pool) record(prefix []uint64, r *Replica) {
	p.mu.Lock()
	defer p.mu.Unlock()
	for _, key := range prefix {
		if e, ok := p.owners[key]; ok {
			e.Value.(*owned).replica = r
			p.recent.MoveToFront(e)
			continue
		}
		p.owners[key] = p.recent.PushFront(&owned{key, r})
		if p.recent.Len() > p.entries {
			delete(p.owners, p.recent.Remove(p.recent.Back()).(*owned).key)
		}
	}
}
