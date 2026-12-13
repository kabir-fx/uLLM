package health

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/routing"
)

const interval = 5 * time.Millisecond

// replica answers check k (from 1) with answer(k), and records whether the router held the
// replica healthy when check k arrived: the result of checks 1 to k-1.
type replica struct {
	mu      sync.Mutex
	seen    []bool
	pool    *routing.Pool
	answer  func(k int, w http.ResponseWriter, r *http.Request)
	checked chan struct{}
}

func start(t *testing.T, answer func(k int, w http.ResponseWriter, r *http.Request), checks int) []bool {
	t.Helper()
	rep := &replica{answer: answer, checked: make(chan struct{})}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/health" || r.Method != http.MethodGet {
			t.Errorf("checked %s %s", r.Method, r.URL.Path)
		}
		rep.mu.Lock()
		rep.seen = append(rep.seen, rep.pool.Replicas()[0].Healthy())
		k := len(rep.seen)
		rep.mu.Unlock()
		if k == checks {
			close(rep.checked)
		}
		rep.answer(k, w, r)
	}))
	t.Cleanup(srv.Close)
	rep.pool = routing.NewPool([]string{strings.TrimPrefix(srv.URL, "http://")}, routing.DefaultBreaker, routing.PrefixAware)
	ctx, cancel := context.WithCancel(context.Background())
	stopped := make(chan struct{})
	go func() { Run(ctx, rep.pool, interval, srv.Client()); close(stopped) }()
	select {
	case <-rep.checked:
	case <-time.After(5 * time.Second):
		t.Fatal("too few checks")
	}
	cancel()
	<-stopped
	rep.mu.Lock()
	defer rep.mu.Unlock()
	return rep.seen[:checks]
}

func status(codes ...int) func(int, http.ResponseWriter, *http.Request) {
	return func(k int, w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(codes[min(k, len(codes))-1])
	}
}

func equal(t *testing.T, got, want []bool) {
	t.Helper()
	for i := range want {
		if got[i] != want[i] {
			t.Fatalf("healthy at checks 1..%d: %v, want %v", len(want), got, want)
		}
	}
}

func TestOnePassBringsAReplicaUpAndThreeMissesTakeItDown(t *testing.T) {
	seen := start(t, status(200, 503), 6)
	equal(t, seen, []bool{false, true, true, true, false, false})
}

func TestOnePassAfterMissesBringsItBack(t *testing.T) {
	seen := start(t, status(503, 503, 503, 200), 5)
	equal(t, seen, []bool{false, false, false, false, true})
}

func TestAPassBetweenMissesStartsTheCountAgain(t *testing.T) {
	seen := start(t, status(200, 503, 503, 200, 503, 503, 503), 8)
	equal(t, seen, []bool{false, true, true, true, true, true, true, false})
}

func TestACheckThatTakesLongerThanTheIntervalIsAMiss(t *testing.T) {
	hang := func(k int, w http.ResponseWriter, r *http.Request) {
		if k > 1 {
			<-r.Context().Done()
			return
		}
		w.WriteHeader(200)
	}
	seen := start(t, hang, 5)
	equal(t, seen, []bool{false, true, true, true, false})
}
