package telemetry

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/metrics"
	"github.com/kabir-fx/uLLM/router/internal/routing"
)

// replica serves /telemetry/stream: connection n (from 0) writes lines(n), then stays open
// until the client leaves, or closes at once when hold(n) is false.
type replica struct {
	*httptest.Server
	conns atomic.Int32
}

func newReplica(t *testing.T, lines func(n int) []string, hold func(n int) bool) *replica {
	t.Helper()
	rep := &replica{}
	rep.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/telemetry/stream" {
			http.NotFound(w, r)
			return
		}
		n := int(rep.conns.Add(1) - 1)
		w.Header().Set("Content-Type", "text/event-stream")
		for _, l := range lines(n) {
			fmt.Fprint(w, l)
		}
		w.(http.Flusher).Flush()
		if hold(n) {
			<-r.Context().Done()
		}
	}))
	t.Cleanup(rep.Close)
	return rep
}

func sse(f frame) string {
	b, _ := json.Marshal(f)
	return "data: " + string(b) + "\n\n"
}

func addr(s *httptest.Server) string { return strings.TrimPrefix(s.URL, "http://") }

func always(int) bool { return true }

// stream starts a fan on the replicas and opens one reader on it.
func stream(t *testing.T, ctx context.Context, reps ...*replica) (*Fan, *bufio.Reader, *routing.Pool) {
	t.Helper()
	var addrs []string
	for _, r := range reps {
		addrs = append(addrs, addr(r.Server))
	}
	pool := routing.NewPool(addrs, routing.DefaultBreaker, routing.PrefixAware)
	f := Start(ctx, pool, http.DefaultClient, metrics.New(pool))
	srv := httptest.NewServer(f)
	t.Cleanup(srv.Close)
	req, _ := http.NewRequestWithContext(ctx, http.MethodGet, srv.URL, nil)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { resp.Body.Close() })
	if ct := resp.Header.Get("Content-Type"); resp.StatusCode != 200 || !strings.HasPrefix(ct, "text/event-stream") {
		t.Fatalf("status %d, content type %q", resp.StatusCode, ct)
	}
	return f, bufio.NewReader(resp.Body), pool
}

// until reads frames until ok says stop, or fails after 5 s.
func until(t *testing.T, body *bufio.Reader, ok func(wire) bool) []wire {
	t.Helper()
	var got []wire
	deadline := time.AfterFunc(5*time.Second, func() { t.Errorf("no frame matched after 5 s; read %d", len(got)) })
	defer deadline.Stop()
	for {
		line, err := body.ReadString('\n')
		if err != nil {
			t.Fatalf("stream ended: %v after %d frames", err, len(got))
		}
		data, found := strings.CutPrefix(line, "data: ")
		if !found {
			continue
		}
		var w wire
		if err := json.Unmarshal([]byte(data), &w); err != nil {
			t.Fatalf("frame %q: %v", data, err)
		}
		got = append(got, w)
		if ok(w) {
			return got
		}
	}
}

func TestTheStreamMergesEveryReplicaAndTheRouter(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	one := func(int) []string { return []string{": keepalive\n\n", sse(upFrame(0, ev("hello"), ev("step")))} }
	a, b := newReplica(t, one, always), newReplica(t, one, always)
	_, body, _ := stream(t, ctx, a, b)
	seen := map[string]bool{}
	until(t, body, func(w wire) bool {
		seen[w.Replica] = true
		return seen[addr(a.Server)] && seen[addr(b.Server)] && seen[RouterTag]
	})
}

func TestADecisionReachesTheStream(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	a := newReplica(t, func(int) []string { return nil }, always)
	f, body, pool := stream(t, ctx, a)
	f.Decided(Decision{Rid: "q0", Replica: pool.Replicas()[0], Rule: routing.ByPrefix, Matched: 2})
	until(t, body, func(w wire) bool {
		for _, e := range w.Events {
			if strings.Contains(string(e), `"rid":"q0"`) {
				return true
			}
		}
		return false
	})
}

func TestAReplicaThatRestartsIsReadAgain(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	a := newReplica(t, func(n int) []string {
		return []string{sse(upFrame(0, ev("hello", "n", fmt.Sprint(n))))}
	}, func(n int) bool { return n > 0 })
	_, body, _ := stream(t, ctx, a)
	until(t, body, func(w wire) bool {
		return w.Replica == addr(a.Server) && len(w.Events) == 1 && string(w.Events[0]) == `{"type":"hello","n":1}`
	})
}

func TestABadFrameEndsTheConnection(t *testing.T) {
	for name, line := range map[string]string{
		"version 2":        `data: {"v":2,"replica":"r1","seq":0,"t":0,"dropped":0,"events":[]}` + "\n\n",
		"not JSON":         "data: {\n\n",
		"untyped event":    `data: {"v":1,"replica":"r1","seq":0,"t":0,"dropped":0,"events":[{}]}` + "\n\n",
		"no events":        `data: {"v":1,"replica":"r1","seq":0,"t":0,"dropped":0}` + "\n\n",
		"null events":      `data: {"v":1,"replica":"r1","seq":0,"t":0,"dropped":0,"events":null}` + "\n\n",
		"line over 4 MiB":  "data: " + strings.Repeat("x", 5<<20) + "\n\n",
		"frame over 4 MiB": strings.Repeat("data: "+strings.Repeat("x", 1<<20)+"\n", 5),
	} {
		t.Run(name, func(t *testing.T) {
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			a := newReplica(t, func(n int) []string {
				if n == 0 {
					return []string{line}
				}
				return []string{sse(upFrame(0, ev("hello")))}
			}, always)
			_, body, _ := stream(t, ctx, a)
			got := until(t, body, func(w wire) bool { return w.Replica == addr(a.Server) })
			if last := got[len(got)-1]; last.V != 1 || len(last.Events) != 1 || types(last)[0] != "hello" {
				t.Fatalf("forwarded %+v, want only the second connection's hello", last)
			}
		})
	}
}

func TestTheEndOfCtxEndsOpenStreams(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	a := newReplica(t, func(int) []string { return nil }, always)
	_, body, _ := stream(t, ctx, a)
	cancel()
	done := make(chan error, 1)
	go func() {
		_, err := body.ReadString(0)
		done <- err
	}()
	select {
	case err := <-done:
		if err == nil {
			t.Fatal("the stream did not end")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("the stream stayed open after ctx ended")
	}
}

func TestAQuietStreamSendsAKeepalive(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	pool := routing.NewPool(nil, routing.DefaultBreaker, routing.PrefixAware)
	f := Start(ctx, pool, http.DefaultClient, metrics.New(pool))
	f.keepalive = 50 * time.Millisecond
	srv := httptest.NewServer(f)
	defer srv.Close()
	resp, err := http.Get(srv.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	line, err := bufio.NewReader(resp.Body).ReadString('\n')
	if err != nil || line != ": keepalive\n" {
		t.Fatalf("read %q, %v; want a keepalive comment", line, err)
	}
}

// keptAlive serves a hello, then a keepalive comment every 10 ms until the client leaves.
func keptAlive(t *testing.T) *replica {
	t.Helper()
	rep := &replica{}
	rep.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rep.conns.Add(1)
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, sse(upFrame(0, ev("hello"))))
		for {
			w.(http.Flusher).Flush()
			select {
			case <-r.Context().Done():
				return
			case <-time.After(10 * time.Millisecond):
				fmt.Fprint(w, ": keepalive\n\n")
			}
		}
	}))
	t.Cleanup(rep.Close)
	return rep
}

func TestAStreamThatSendsKeepalivesStaysOpenPastTheGap(t *testing.T) {
	defer func(was time.Duration) { upstreamGap = was }(upstreamGap)
	upstreamGap = 100 * time.Millisecond
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	a := keptAlive(t)
	_, body, _ := stream(t, ctx, a)
	until(t, body, func(w wire) bool { return w.Replica == addr(a.Server) })
	time.Sleep(retryAfter + 4*upstreamGap)
	if n := a.conns.Load(); n != 1 {
		t.Fatalf("%d connections; a stream with keepalives was cut", n)
	}
}

func TestASilentStreamIsCutAfterTheGap(t *testing.T) {
	defer func(was time.Duration) { upstreamGap = was }(upstreamGap)
	upstreamGap = 100 * time.Millisecond
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	a := newReplica(t, func(n int) []string { return []string{sse(upFrame(0, ev("hello", "n", fmt.Sprint(n))))} }, always)
	_, body, _ := stream(t, ctx, a)
	until(t, body, func(w wire) bool {
		return w.Replica == addr(a.Server) && len(w.Events) == 1 && string(w.Events[0]) == `{"type":"hello","n":1}`
	})
}
