//go:build chaos

// The connected-trace test (O4, decision 0052): a real `ullm serve --fake` behind the router,
// both sending spans to one OTLP/HTTP receiver. `make tracing` runs it.
package main

import (
	"bufio"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/health"
	"github.com/kabir-fx/uLLM/router/internal/metrics"
	"github.com/kabir-fx/uLLM/router/internal/proxy"
	"github.com/kabir-fx/uLLM/router/internal/routing"
	"github.com/kabir-fx/uLLM/router/internal/telemetry"
	collector "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	tracepb "go.opentelemetry.io/proto/otlp/trace/v1"
	"google.golang.org/protobuf/proto"
)

// span is one received span with the service that sent it.
type span struct {
	service string
	*tracepb.Span
}

// receiver takes OTLP/HTTP protobuf exports, as a collector does.
type receiver struct {
	mu    sync.Mutex
	spans []span
	bad   []string
}

func (rc *receiver) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	body, _ := io.ReadAll(r.Body)
	var req collector.ExportTraceServiceRequest
	rc.mu.Lock()
	defer rc.mu.Unlock()
	if r.URL.Path != "/v1/traces" || r.Header.Get("Content-Type") != "application/x-protobuf" || proto.Unmarshal(body, &req) != nil {
		rc.bad = append(rc.bad, r.URL.Path+" "+r.Header.Get("Content-Type"))
		w.WriteHeader(400)
		return
	}
	for _, rs := range req.ResourceSpans {
		service := ""
		for _, kv := range rs.Resource.GetAttributes() {
			if kv.Key == "service.name" {
				service = kv.Value.GetStringValue()
			}
		}
		for _, ss := range rs.ScopeSpans {
			for _, s := range ss.Spans {
				rc.spans = append(rc.spans, span{service, s})
			}
		}
	}
	w.Header().Set("Content-Type", "application/x-protobuf")
	w.WriteHeader(200)
}

func (rc *receiver) trace(id []byte) map[string][]span {
	rc.mu.Lock()
	defer rc.mu.Unlock()
	out := map[string][]span{}
	for _, s := range rc.spans {
		if string(s.TraceId) == string(id) {
			out[s.Name] = append(out[s.Name], s)
		}
	}
	return out
}

func randomBytes(t *testing.T, n int) []byte {
	t.Helper()
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		t.Fatal(err)
	}
	return b
}

// sent is one client request: its trace, its own span id, what the reply said, and the
// client's time to first token, measured from the request to the first content it read.
type sent struct {
	traceID, spanID  []byte
	completionTokens int64
	ttft             time.Duration
}

func send(t *testing.T, url string, streamed bool) sent {
	t.Helper()
	s := sent{traceID: randomBytes(t, 16), spanID: randomBytes(t, 8)}
	body := `{"model":"fake","messages":[{"role":"user","content":"hi"}],"max_tokens":8`
	if streamed {
		body += `,"stream":true,"stream_options":{"include_usage":true}`
	}
	req, err := http.NewRequest("POST", url+"/v1/chat/completions", strings.NewReader(body+"}"))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("traceparent", "00-"+hex.EncodeToString(s.traceID)+"-"+hex.EncodeToString(s.spanID)+"-01")
	start := time.Now()
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		t.Fatalf("status %d", resp.StatusCode)
	}
	type usage struct {
		CompletionTokens int64 `json:"completion_tokens"`
	}
	if !streamed {
		var reply struct{ Usage usage }
		if err := json.NewDecoder(resp.Body).Decode(&reply); err != nil {
			t.Fatal(err)
		}
		s.ttft = time.Since(start)
		s.completionTokens = reply.Usage.CompletionTokens
		return s
	}
	lines := bufio.NewScanner(resp.Body)
	for lines.Scan() {
		line := lines.Text()
		if s.ttft == 0 && strings.Contains(line, `"content":`) {
			s.ttft = time.Since(start)
		}
		var chunk struct{ Usage *usage }
		if data, ok := strings.CutPrefix(line, "data: {"); ok && json.Unmarshal([]byte("{"+data), &chunk) == nil && chunk.Usage != nil {
			s.completionTokens = chunk.Usage.CompletionTokens
		}
	}
	return s
}

func TestTraceIsOneConnectedTracePerRequest(t *testing.T) {
	rc := &receiver{}
	collectorSrv := httptest.NewServer(rc)
	defer collectorSrv.Close()

	addr := freeAddr(t)
	eng := startEngine(t, addr, "--otlp-endpoint", collectorSrv.URL)

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	tracers, shutdown, err := tracerProvider(ctx, collectorSrv.URL, "router-under-test")
	if err != nil {
		t.Fatal(err)
	}
	pool := routing.NewPool([]string{addr}, routing.DefaultBreaker, routing.PrefixAware)
	m := metrics.New(pool)
	healthDone := make(chan struct{})
	go func() { health.Run(ctx, pool, interval, &http.Client{}); close(healthDone) }()
	defer func() { cancel(); <-healthDone }()
	router := httptest.NewServer(newHandler(pool, m, proxy.DefaultTimeouts, tracers.Tracer("ullm-router"), telemetry.Start(ctx, pool, &http.Client{}, m), nil))
	defer router.Close()
	waitFor(t, 5*interval, "the replica healthy", func() bool { return pool.Replicas()[0].Healthy() })

	requests := []sent{send(t, router.URL, false), send(t, router.URL, true)}

	// Both sides send what is left when they stop.
	eng.stop()
	if err := shutdown(context.Background()); err != nil {
		t.Fatal(err)
	}
	if len(rc.bad) > 0 {
		t.Fatalf("exports the receiver could not read: %v", rc.bad)
	}

	chain := []struct{ name, parent, service string }{
		{"router.request", "", "ullm-router"},
		{"router.forward", "router.request", "ullm-router"},
		{"api.request", "router.forward", "ullm"},
		{"queue.wait", "api.request", "ullm"},
		{"engine.prefill", "api.request", "ullm"},
		{"engine.decode", "api.request", "ullm"},
	}
	for i, req := range requests {
		spans := rc.trace(req.traceID)
		if len(spans) != len(chain) {
			t.Fatalf("request %d: trace has spans %v, want one each of %v", i, names(spans), chain)
		}
		for _, link := range chain {
			got := spans[link.name]
			if len(got) != 1 {
				t.Fatalf("request %d: %d %s spans", i, len(got), link.name)
			}
			want := req.spanID
			if link.parent != "" {
				want = spans[link.parent][0].SpanId
			}
			if string(got[0].ParentSpanId) != string(want) {
				t.Errorf("request %d: %s's parent is %x, want %s %x", i, link.name, got[0].ParentSpanId, link.parent, want)
			}
			if got[0].service != link.service {
				t.Errorf("request %d: %s came from %q, want %q", i, link.name, got[0].service, link.service)
			}
		}
		if tokens := intAttr(spans["engine.decode"][0], "tokens"); tokens != req.completionTokens || tokens == 0 {
			t.Errorf("request %d: engine.decode tokens %d, the reply's completion_tokens %d", i, tokens, req.completionTokens)
		}
		if f, a := spans["router.forward"][0], spans["api.request"][0]; f.StartTimeUnixNano > a.StartTimeUnixNano {
			t.Errorf("request %d: api.request starts before the router.forward that sent it", i)
		}
		server := time.Duration(spans["engine.prefill"][0].EndTimeUnixNano - spans["queue.wait"][0].StartTimeUnixNano)
		if server > req.ttft {
			t.Errorf("request %d: the server's TTFT %v is over the client's %v", i, server, req.ttft)
		}
		t.Logf("request %d: server TTFT %v, client TTFT %v", i, server, req.ttft)
	}
}

func names(spans map[string][]span) []string {
	var out []string
	for name, s := range spans {
		for range s {
			out = append(out, name)
		}
	}
	return out
}

func intAttr(s span, key string) int64 {
	for _, kv := range s.Attributes {
		if kv.Key == key {
			return kv.Value.GetIntValue()
		}
	}
	return -1
}
