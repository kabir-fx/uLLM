// Package routing owns the replicas the router can send to and chooses among them
// (decision 0044).
package routing

import (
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

// Begin counts a request as open on r until the returned func runs.
func (r *Replica) Begin() (done func()) {
	r.inFlight.Add(1)
	return func() { r.inFlight.Add(-1) }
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

// Pick returns the next healthy replica not in tried, round-robin, or false when none is left.
func (p *Pool) Pick(tried []*Replica) (*Replica, bool) {
	open := make([]*Replica, 0, len(p.replicas))
	for _, r := range p.replicas {
		if r.Healthy() && !slices.Contains(tried, r) {
			open = append(open, r)
		}
	}
	if len(open) == 0 {
		return nil, false
	}
	return open[(p.next.Add(1)-1)%uint64(len(open))], true
}
