// Package metrics counts what the router does and writes it in the Prometheus text format
// (R8, decision 0045). Gauges are read from the pool when rendered, so they have one owner.
package metrics

import (
	"fmt"
	"io"
	"sync/atomic"

	"github.com/kabir-fx/uLLM/router/internal/routing"
)

// ContentType is the Prometheus text exposition format 0.0.4.
const ContentType = "text/plain; version=0.0.4; charset=utf-8"

var ruleNames = [routing.Rules]string{routing.ByLeastLoad: "least-load", routing.ByPrefix: "prefix", routing.ByRoundRobin: "round-robin"}

type perReplica struct {
	requests, upstreamErrors atomic.Uint64
}

type Router struct {
	pool               *routing.Pool
	replicas           map[*routing.Replica]*perReplica
	decisions          [routing.Rules]atomic.Uint64
	retries, noReplica atomic.Uint64
	telemetryDropped   atomic.Uint64
}

func New(pool *routing.Pool) *Router {
	m := &Router{pool: pool, replicas: map[*routing.Replica]*perReplica{}}
	for _, r := range pool.Replicas() {
		m.replicas[r] = &perReplica{}
	}
	return m
}

func (m *Router) Committed(r *routing.Replica)     { m.replicas[r].requests.Add(1) }
func (m *Router) UpstreamError(r *routing.Replica) { m.replicas[r].upstreamErrors.Add(1) }
func (m *Router) Decided(r routing.Rule)           { m.decisions[r].Add(1) }
func (m *Router) Retried()                         { m.retries.Add(1) }
func (m *Router) NoReplica()                       { m.noReplica.Add(1) }

// TelemetryDropped counts events the fan-in dropped (decision 0050).
func (m *Router) TelemetryDropped(n uint64) { m.telemetryDropped.Add(n) }

func (m *Router) TelemetryDroppedTotal() uint64 { return m.telemetryDropped.Load() }

// Render writes every series. Replica addresses are checked at startup, so they need no escaping.
func (m *Router) Render(w io.Writer) {
	family := func(name, kind, help string) {
		fmt.Fprintf(w, "# HELP %s %s\n# TYPE %s %s\n", name, help, name, kind)
	}
	byReplica := func(name string, value func(*routing.Replica) uint64) {
		for _, r := range m.pool.Replicas() {
			fmt.Fprintf(w, "%s{replica=%q} %d\n", name, r.Addr, value(r))
		}
	}

	family("ullm_router_requests_total", "counter", "Replies the router committed from each replica.")
	byReplica("ullm_router_requests_total", func(r *routing.Replica) uint64 { return m.replicas[r].requests.Load() })
	family("ullm_router_routing_decisions_total", "counter", "Replicas picked, by the rule that picked them.")
	for r := range routing.Rules {
		fmt.Fprintf(w, "ullm_router_routing_decisions_total{kind=%q} %d\n", ruleNames[r], m.decisions[r].Load())
	}
	family("ullm_router_retries_total", "counter", "Requests sent again to another replica before the first byte.")
	fmt.Fprintf(w, "ullm_router_retries_total %d\n", m.retries.Load())
	family("ullm_router_upstream_errors_total", "counter", "Requests to each replica that failed: a refused dial, no reply, or a reply cut short.")
	byReplica("ullm_router_upstream_errors_total", func(r *routing.Replica) uint64 { return m.replicas[r].upstreamErrors.Load() })
	family("ullm_router_no_replica_total", "counter", "Requests refused because no healthy replica was left to try.")
	fmt.Fprintf(w, "ullm_router_no_replica_total %d\n", m.noReplica.Load())
	family("ullm_router_telemetry_dropped_total", "counter", "Telemetry events the fan-in dropped: decisions on a full queue, and the events of frames a slow reader lost.")
	fmt.Fprintf(w, "ullm_router_telemetry_dropped_total %d\n", m.telemetryDropped.Load())
	family("ullm_router_replica_healthy", "gauge", "1 while the health checks route to the replica, else 0.")
	byReplica("ullm_router_replica_healthy", func(r *routing.Replica) uint64 {
		if r.Healthy() {
			return 1
		}
		return 0
	})
	family("ullm_router_in_flight", "gauge", "Requests the router has open on each replica.")
	byReplica("ullm_router_in_flight", func(r *routing.Replica) uint64 { return uint64(r.InFlight()) })
	family("ullm_router_breaker_state", "gauge", "Each replica's circuit breaker: 0 closed, 1 half-open, 2 open.")
	byReplica("ullm_router_breaker_state", func(r *routing.Replica) uint64 { return uint64(r.Breaker()) })
}
