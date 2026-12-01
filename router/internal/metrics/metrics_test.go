package metrics

import (
	"strings"
	"testing"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/routing"
)

// The expected text is written by hand from the Prometheus text exposition format 0.0.4.
func TestRenderWritesEveryCounterAndGauge(t *testing.T) {
	pool := routing.NewPool([]string{"127.0.0.1:8001", "127.0.0.1:8002"}, routing.Breaker{Failures: 1, Cooldown: time.Hour}, routing.PrefixAware)
	a, b := pool.Replicas()[0], pool.Replicas()[1]
	a.SetHealthy(true)
	failed, _ := pool.Pick(nil, nil)
	failed.Done(routing.Failed) // opens a's breaker
	b.SetHealthy(true)
	open, _ := pool.Pick(nil, nil)
	defer open.Done(routing.Succeeded)
	b.SetHealthy(false)

	m := New(pool)
	m.Committed(a)
	m.Committed(a)
	m.Committed(b)
	m.Decided(routing.ByLeastLoad)
	m.Decided(routing.ByPrefix)
	m.Decided(routing.ByPrefix)
	m.Decided(routing.ByRoundRobin)
	m.Decided(routing.ByRoundRobin)
	m.Decided(routing.ByRoundRobin)
	m.Retried()
	m.UpstreamError(b)
	m.NoReplica()
	m.TelemetryDropped(5)

	var out strings.Builder
	m.Render(&out)
	want := `# HELP ullm_router_requests_total Replies the router committed from each replica.
# TYPE ullm_router_requests_total counter
ullm_router_requests_total{replica="127.0.0.1:8001"} 2
ullm_router_requests_total{replica="127.0.0.1:8002"} 1
# HELP ullm_router_routing_decisions_total Replicas picked, by the rule that picked them.
# TYPE ullm_router_routing_decisions_total counter
ullm_router_routing_decisions_total{kind="least-load"} 1
ullm_router_routing_decisions_total{kind="prefix"} 2
ullm_router_routing_decisions_total{kind="round-robin"} 3
# HELP ullm_router_retries_total Requests sent again to another replica before the first byte.
# TYPE ullm_router_retries_total counter
ullm_router_retries_total 1
# HELP ullm_router_upstream_errors_total Requests to each replica that failed: a refused dial, no reply, or a reply cut short.
# TYPE ullm_router_upstream_errors_total counter
ullm_router_upstream_errors_total{replica="127.0.0.1:8001"} 0
ullm_router_upstream_errors_total{replica="127.0.0.1:8002"} 1
# HELP ullm_router_no_replica_total Requests refused because no healthy replica was left to try.
# TYPE ullm_router_no_replica_total counter
ullm_router_no_replica_total 1
# HELP ullm_router_telemetry_dropped_total Telemetry events the fan-in dropped: decisions on a full queue, and the events of frames a slow reader lost.
# TYPE ullm_router_telemetry_dropped_total counter
ullm_router_telemetry_dropped_total 5
# HELP ullm_router_replica_healthy 1 while the health checks route to the replica, else 0.
# TYPE ullm_router_replica_healthy gauge
ullm_router_replica_healthy{replica="127.0.0.1:8001"} 1
ullm_router_replica_healthy{replica="127.0.0.1:8002"} 0
# HELP ullm_router_in_flight Requests the router has open on each replica.
# TYPE ullm_router_in_flight gauge
ullm_router_in_flight{replica="127.0.0.1:8001"} 0
ullm_router_in_flight{replica="127.0.0.1:8002"} 1
# HELP ullm_router_breaker_state Each replica's circuit breaker: 0 closed, 1 half-open, 2 open.
# TYPE ullm_router_breaker_state gauge
ullm_router_breaker_state{replica="127.0.0.1:8001"} 2
ullm_router_breaker_state{replica="127.0.0.1:8002"} 0
`
	if out.String() != want {
		t.Fatalf("got\n%s\nwant\n%s", out.String(), want)
	}
}
