package proxy

import (
	"net/http"
	"strings"
	"sync"
	"testing"

	"github.com/kabir-fx/uLLM/router/internal/routing"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/sdk/trace/tracetest"
	"go.opentelemetry.io/otel/trace"
)

const (
	traceID     = "4bf92f3577b34da6a3ce929d0e0e4736"
	clientSpan  = "00f067aa0ba902b7"
	traceparent = "00-" + traceID + "-" + clientSpan + "-01"
)

// headers records the traceparent each request reached the replica with.
type headers struct {
	mu  sync.Mutex
	got []string
}

func (h *headers) replica(t *testing.T) *upstream {
	return serve(t, func(w http.ResponseWriter, r *http.Request) {
		h.mu.Lock()
		h.got = append(h.got, r.Header.Get("traceparent"))
		h.mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"ok":true}`))
	})
}

func (h *headers) all() []string {
	h.mu.Lock()
	defer h.mu.Unlock()
	return append([]string(nil), h.got...)
}

func spanRecorder(t *testing.T) (*tracetest.SpanRecorder, trace.Tracer) {
	t.Helper()
	rec := tracetest.NewSpanRecorder()
	tp := sdktrace.NewTracerProvider(sdktrace.WithSpanProcessor(rec))
	return rec, tp.Tracer("test")
}

func postWith(t *testing.T, url, header string) *http.Response {
	t.Helper()
	req, err := http.NewRequest("POST", url+"/v1/chat/completions", strings.NewReader(`{}`))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Content-Type", "application/json")
	if header != "" {
		req.Header.Set("traceparent", header)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	read(t, resp)
	resp.Body.Close()
	return resp
}

func byName(spans []sdktrace.ReadOnlySpan, name string) []sdktrace.ReadOnlySpan {
	var out []sdktrace.ReadOnlySpan
	for _, s := range spans {
		if s.Name() == name {
			out = append(out, s)
		}
	}
	return out
}

func attr(s sdktrace.ReadOnlySpan, key string) attribute.Value {
	for _, kv := range s.Attributes() {
		if string(kv.Key) == key {
			return kv.Value
		}
	}
	return attribute.Value{}
}

func TestARequestIsOneRouterRequestSpanAndTheReplicaGetsItsForwardSpan(t *testing.T) {
	rec, tracer := spanRecorder(t)
	var h headers
	up := h.replica(t)
	r := routeTraced(t, routing.DefaultBreaker, tracer, up)

	if resp := postWith(t, r.url, traceparent); resp.StatusCode != 200 {
		t.Fatalf("status %d", resp.StatusCode)
	}

	spans := rec.Ended()
	requests, forwards := byName(spans, "router.request"), byName(spans, "router.forward")
	if len(spans) != 2 || len(requests) != 1 || len(forwards) != 1 {
		t.Fatalf("spans %v", spans)
	}
	req, fwd := requests[0], forwards[0]
	if req.SpanKind() != trace.SpanKindServer || fwd.SpanKind() != trace.SpanKindClient {
		t.Errorf("kinds %v, %v", req.SpanKind(), fwd.SpanKind())
	}
	if req.SpanContext().TraceID().String() != traceID || !req.Parent().IsRemote() || req.Parent().SpanID().String() != clientSpan {
		t.Errorf("router.request's parent is %v, want the client's span", req.Parent())
	}
	if fwd.Parent().SpanID() != req.SpanContext().SpanID() {
		t.Errorf("router.forward's parent is %v, want router.request", fwd.Parent())
	}
	if got, want := attr(fwd, "replica").AsString(), up.addr; got != want {
		t.Errorf("replica %q, want %q", got, want)
	}
	if attr(fwd, "retry").AsBool() || attr(fwd, "status").AsInt64() != 200 {
		t.Errorf("retry %v, status %v", attr(fwd, "retry"), attr(fwd, "status"))
	}
	want := "00-" + traceID + "-" + fwd.SpanContext().SpanID().String() + "-01"
	if got := h.all(); len(got) != 1 || got[0] != want {
		t.Errorf("the replica got traceparent %q, want %q", got, want)
	}
	if req.Status().Code == codes.Error || fwd.Status().Code == codes.Error {
		t.Errorf("statuses %v, %v", req.Status(), fwd.Status())
	}
}

func TestARetryIsASecondForwardUnderTheSameRouterRequest(t *testing.T) {
	rec, tracer := spanRecorder(t)
	var h headers
	r := routeTraced(t, routing.DefaultBreaker, tracer, refused(t), h.replica(t))

	if resp := postWith(t, r.url, traceparent); resp.StatusCode != 200 {
		t.Fatalf("status %d", resp.StatusCode)
	}

	spans := rec.Ended()
	requests, forwards := byName(spans, "router.request"), byName(spans, "router.forward")
	if len(requests) != 1 || len(forwards) != 2 {
		t.Fatalf("spans %v", spans)
	}
	first, second := forwards[0], forwards[1]
	for _, f := range forwards {
		if f.Parent().SpanID() != requests[0].SpanContext().SpanID() {
			t.Errorf("%v is not under router.request", f)
		}
	}
	if attr(first, "retry").AsBool() || first.Status().Code != codes.Error || attr(first, "status").AsInt64() != 0 {
		t.Errorf("first attempt: retry %v, status %v, http %v", attr(first, "retry"), first.Status(), attr(first, "status"))
	}
	if !attr(second, "retry").AsBool() || second.Status().Code == codes.Error {
		t.Errorf("second attempt: retry %v, status %v", attr(second, "retry"), second.Status())
	}
	want := "00-" + traceID + "-" + second.SpanContext().SpanID().String() + "-01"
	if got := h.all(); len(got) != 1 || got[0] != want {
		t.Errorf("the replica got traceparent %q, want %q", got, want)
	}
}

func TestAnInvalidTraceparentStartsANewTrace(t *testing.T) {
	for _, header := range []string{"", "garbage", "00-" + strings.Repeat("0", 32) + "-" + clientSpan + "-01"} {
		rec, tracer := spanRecorder(t)
		var h headers
		r := routeTraced(t, routing.DefaultBreaker, tracer, h.replica(t))
		postWith(t, r.url, header)
		req := byName(rec.Ended(), "router.request")[0]
		if req.Parent().IsValid() || !req.SpanContext().IsValid() || req.SpanContext().TraceID().String() == traceID {
			t.Errorf("%q: router.request has parent %v and context %v", header, req.Parent(), req.SpanContext())
		}
	}
}

func TestWithTracingOffTheReplicaGetsTheClientsHeaderUntouched(t *testing.T) {
	var h headers
	r := route(t, h.replica(t))
	postWith(t, r.url, traceparent)
	postWith(t, r.url, "")
	if got := h.all(); len(got) != 2 || got[0] != traceparent || got[1] != "" {
		t.Errorf("the replica got %q", got)
	}
}

func TestNoReplicaEndsTheRouterRequestWithAnError(t *testing.T) {
	rec, tracer := spanRecorder(t)
	r := routeTraced(t, routing.DefaultBreaker, tracer, refused(t))
	if resp := postWith(t, r.url, traceparent); resp.StatusCode != 503 {
		t.Fatalf("status %d", resp.StatusCode)
	}
	req := byName(rec.Ended(), "router.request")[0]
	if req.Status().Code != codes.Error {
		t.Errorf("router.request status %v", req.Status())
	}
}

func TestTheClientsTracestateIsDroppedWithAnInvalidTraceparent(t *testing.T) {
	_, tracer := spanRecorder(t)
	var got []string
	var mu sync.Mutex
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		got = append(got, r.Header.Get("tracestate"))
		mu.Unlock()
	})
	r := routeTraced(t, routing.DefaultBreaker, tracer, up)
	for _, header := range []string{"garbage", traceparent} {
		req, _ := http.NewRequest("POST", r.url+"/v1/chat/completions", strings.NewReader(`{}`))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("traceparent", header)
		req.Header.Set("tracestate", "vendor=abc")
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
	}
	mu.Lock()
	defer mu.Unlock()
	if len(got) != 2 || got[0] != "" || got[1] != "vendor=abc" {
		t.Errorf("the replica got tracestate %q, want none after an invalid traceparent and vendor=abc after a valid one", got)
	}
}
