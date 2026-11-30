// Package routing owns the replicas the router can send to and chooses among them
// (decisions 0045 and 0046).
package routing

import (
	"cmp"
	"slices"
	"sync/atomic"
)

// Replica is one engine process. Only the health loop writes its health flag.
type Replica struct {
	Addr     string
	healthy  atomic.Bool
	inFlight atomic.Int64
}

func (r *Replica) Healthy() bool { return r.healthy.Load() }

func (r *Replica) SetHealthy(ok bool) { r.healthy.Store(ok) }

func (r *Replica) InFlight() int64 { return r.inFlight.Load() }

// Outcome is what one attempt says about the health of its replica.
type Outcome int

const (
	NoVerdict Outcome = iota // the client left, or the replica was busy
	Succeeded
	Failed
)

// Lease is one attempt on Replica, open from Pick until Done.
type Lease struct {
	Replica *Replica
}

// Done ends the attempt with its outcome. Call it exactly once per lease.
func (l Lease) Done(o Outcome) {
	l.Replica.inFlight.Add(-1)
}

// Pool is the fixed set of replicas. A replica starts down until a health check passes.
type Pool struct {
	replicas []*Replica
	next     atomic.Uint64
}

func NewPool(addrs []string) *Pool {
	p := &Pool{}
	for _, a := range addrs {
		p.replicas = append(p.replicas, &Replica{Addr: a})
	}
	return p
}

func (p *Pool) Replicas() []*Replica { return p.replicas }

// Pick leases the healthy replica not in tried with the fewest open requests, or returns
// false when none is left. Ties take turns: each call starts one candidate later. The count
// is an estimate: two concurrent picks may both see the same minimum.
func (p *Pool) Pick(tried []*Replica) (Lease, bool) {
	var open []*Replica
	for _, r := range p.replicas {
		if r.Healthy() && !slices.Contains(tried, r) {
			open = append(open, r)
		}
	}
	if len(open) == 0 {
		return Lease{}, false
	}
	start := int((p.next.Add(1) - 1) % uint64(len(open)))
	open = slices.Concat(open[start:], open[:start])
	r := slices.MinFunc(open, func(a, b *Replica) int { return cmp.Compare(a.InFlight(), b.InFlight()) })
	r.inFlight.Add(1)
	return Lease{Replica: r}, true
}
