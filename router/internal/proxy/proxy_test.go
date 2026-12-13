package proxy

import (
	"bufio"
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/metrics"
	"github.com/kabir-fx/uLLM/router/internal/routing"
	"github.com/kabir-fx/uLLM/router/internal/telemetry"
	"go.opentelemetry.io/otel/trace"
	"go.opentelemetry.io/otel/trace/noop"
)

var short = Timeouts{Connect: time.Second, FirstByte: 2 * time.Second, Gap: 200 * time.Millisecond}

type upstream struct {
	addr string
	hits atomic.Int64
}

// serve starts a replica that counts its requests and answers with h.
func serve(t *testing.T, h http.HandlerFunc) *upstream {
	t.Helper()
	u := &upstream{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		u.hits.Add(1)
		h(w, r)
	}))
	t.Cleanup(srv.Close)
	u.addr = strings.TrimPrefix(srv.URL, "http://")
	return u
}

// refused is an address where nothing listens: a dial there fails at once.
func refused(t *testing.T) *upstream {
	t.Helper()
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	addr := l.Addr().String()
	l.Close()
	return &upstream{addr: addr}
}

type router struct {
	url       string
	metrics   *metrics.Router
	pool      *routing.Pool
	decisions *decisions
}

// decisions records what the proxy reports, as the telemetry fan-in would receive it.
type decisions struct {
	mu  sync.Mutex
	got []telemetry.Decision
}

func (d *decisions) Decided(x telemetry.Decision) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.got = append(d.got, x)
}

func (d *decisions) all() []telemetry.Decision {
	d.mu.Lock()
	defer d.mu.Unlock()
	return slices.Clone(d.got)
}

// route starts the proxy in front of the upstreams, all healthy, picked in this order.
func route(t *testing.T, ups ...*upstream) *router {
	t.Helper()
	return routeWith(t, routing.DefaultBreaker, ups...)
}

func routeWith(t *testing.T, b routing.Breaker, ups ...*upstream) *router {
	t.Helper()
	return routeTraced(t, b, noop.NewTracerProvider().Tracer(""), ups...)
}

func routeTraced(t *testing.T, b routing.Breaker, tracer trace.Tracer, ups ...*upstream) *router {
	t.Helper()
	var addrs []string
	for _, u := range ups {
		addrs = append(addrs, u.addr)
	}
	pool := routing.NewPool(addrs, b, routing.PrefixAware)
	for _, r := range pool.Replicas() {
		r.SetHealthy(true)
	}
	m := metrics.New(pool)
	d := &decisions{}
	srv := httptest.NewServer(New(pool, m, short, d, tracer, nil))
	t.Cleanup(srv.Close)
	return &router{url: srv.URL, metrics: m, pool: pool, decisions: d}
}

func (r *router) value(t *testing.T, series string) int {
	t.Helper()
	var out strings.Builder
	r.metrics.Render(&out)
	m := regexp.MustCompile(`(?m)^` + regexp.QuoteMeta(series) + ` (\d+)$`).FindStringSubmatch(out.String())
	if m == nil {
		t.Fatalf("no series %s in\n%s", series, out.String())
	}
	v, _ := strconv.Atoi(m[1])
	return v
}

func post(t *testing.T, url, body string) *http.Response {
	t.Helper()
	resp, err := http.Post(url+"/v1/chat/completions", "application/json", strings.NewReader(body))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { resp.Body.Close() })
	return resp
}

func read(t *testing.T, resp *http.Response) string {
	t.Helper()
	b, err := io.ReadAll(resp.Body)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

type apiError struct {
	Error struct {
		Message string  `json:"message"`
		Type    string  `json:"type"`
		Param   *string `json:"param"`
		Code    string  `json:"code"`
	} `json:"error"`
}

func decodeError(t *testing.T, text string) apiError {
	t.Helper()
	var e apiError
	if err := json.Unmarshal([]byte(text), &e); err != nil {
		t.Fatalf("not an error body: %q", text)
	}
	return e
}

func TestForwardsTheRequestAndTheReply(t *testing.T) {
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Request-Id", "abc")
		w.WriteHeader(201)
		fmt.Fprintf(w, "%s %s %s %s %s", r.Method, r.URL.Path, r.Host, r.Header.Get("Traceparent"), body)
	})
	rt := route(t, up)
	req, _ := http.NewRequest(http.MethodPost, rt.url+"/v1/chat/completions", strings.NewReader(`{"x":1}`))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Traceparent", "00-trace-span-01")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	want := fmt.Sprintf(`POST /v1/chat/completions %s 00-trace-span-01 {"x":1}`, up.addr)
	if got := read(t, resp); got != want {
		t.Fatalf("upstream saw %q, want %q", got, want)
	}
	if resp.StatusCode != 201 || resp.Header.Get("X-Request-Id") != "abc" {
		t.Fatalf("status %d, headers %v", resp.StatusCode, resp.Header)
	}
	if resp.Header.Get("X-Ullm-Replica") != up.addr {
		t.Fatalf("X-Ullm-Replica %q, want %q", resp.Header.Get("X-Ullm-Replica"), up.addr)
	}
	if rt.value(t, fmt.Sprintf(`ullm_router_requests_total{replica="%s"}`, up.addr)) != 1 {
		t.Fatal("requests_total not counted")
	}
	if rt.value(t, `ullm_router_routing_decisions_total{kind="least-load"}`) != 1 {
		t.Fatal("routing decision not counted")
	}
}

func TestFlushesEachChunkAsItArrives(t *testing.T) {
	next := make(chan struct{})
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, "data: one\n\n")
		w.(http.Flusher).Flush()
		<-next
		fmt.Fprint(w, "data: [DONE]\n\n")
	})
	resp := post(t, route(t, up).url, "{}")
	lines := bufio.NewReader(resp.Body)
	got := make(chan string)
	go func() {
		line, _ := lines.ReadString('\n')
		got <- line
	}()
	select {
	case line := <-got:
		if line != "data: one\n" {
			t.Fatalf("first line %q", line)
		}
	case <-time.After(short.Gap / 2): // sooner than the gap timer, which flushes as it ends a reply
		t.Fatal("the first chunk did not reach the client before the second was sent")
	}
	close(next)
	rest, _ := io.ReadAll(lines)
	if string(rest) != "\ndata: [DONE]\n\n" {
		t.Fatalf("rest of the reply %q", rest)
	}
}

func TestARefusedConnectionIsRetriedOnAnotherReplica(t *testing.T) {
	dead := refused(t)
	live := serve(t, func(w http.ResponseWriter, r *http.Request) { fmt.Fprint(w, "ok") })
	rt := route(t, dead, live)
	resp := post(t, rt.url, "{}")
	if read(t, resp) != "ok" || resp.Header.Get("X-Ullm-Replica") != live.addr {
		t.Fatalf("status %d from %q", resp.StatusCode, resp.Header.Get("X-Ullm-Replica"))
	}
	if rt.value(t, "ullm_router_retries_total") != 1 {
		t.Fatal("retry not counted")
	}
	if rt.value(t, fmt.Sprintf(`ullm_router_upstream_errors_total{replica="%s"}`, dead.addr)) != 1 {
		t.Fatal("the refused dial is not an upstream error")
	}
	rt.pool.Replicas()[0].SetHealthy(false) // so the next request takes one attempt
	read(t, post(t, rt.url, "{}"))
	got := rt.decisions.all()
	if len(got) != 3 {
		t.Fatalf("reported %d decisions, want 3", len(got))
	}
	first, retry, next := got[0], got[1], got[2]
	if first.Replica.Addr != dead.addr || first.Retry || retry.Replica.Addr != live.addr || !retry.Retry {
		t.Fatalf("attempts %+v then %+v, want the dead replica, then the retry on the live one", first, retry)
	}
	if first.Rid == "" || retry.Rid != first.Rid || next.Rid == first.Rid || next.Retry {
		t.Fatalf("rids %q %q %q: want one per request, shared by its attempts", first.Rid, retry.Rid, next.Rid)
	}
}

func TestA503IsRetriedOnAnotherReplica(t *testing.T) {
	full := serve(t, func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(503) })
	live := serve(t, func(w http.ResponseWriter, r *http.Request) { fmt.Fprint(w, "ok") })
	rt := route(t, full, live)
	resp := post(t, rt.url, `{"big":"body"}`)
	if resp.StatusCode != 200 || read(t, resp) != "ok" {
		t.Fatalf("status %d", resp.StatusCode)
	}
	if full.hits.Load() != 1 || live.hits.Load() != 1 {
		t.Fatalf("hits %d and %d", full.hits.Load(), live.hits.Load())
	}
}

func TestTheRetrySendsTheSameBody(t *testing.T) {
	full := serve(t, func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.ReadAll(r.Body)
		w.WriteHeader(503)
	})
	echo := serve(t, func(w http.ResponseWriter, r *http.Request) { _, _ = io.Copy(w, r.Body) })
	if got := read(t, post(t, route(t, full, echo).url, `{"same":true}`)); got != `{"same":true}` {
		t.Fatalf("the retry sent %q", got)
	}
}

func TestWhenEveryReplicaAnswers503TheLastOneGoesToTheClient(t *testing.T) {
	busy := func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Retry-After", "1")
		w.WriteHeader(503)
		fmt.Fprint(w, `{"error":"full"}`)
	}
	a, b := serve(t, busy), serve(t, busy)
	rt := route(t, a, b)
	resp := post(t, rt.url, "{}")
	if resp.StatusCode != 503 || resp.Header.Get("Retry-After") != "1" || read(t, resp) != `{"error":"full"}` {
		t.Fatalf("status %d, headers %v", resp.StatusCode, resp.Header)
	}
	if a.hits.Load() != 1 || b.hits.Load() != 1 {
		t.Fatalf("hits %d and %d, want 1 each", a.hits.Load(), b.hits.Load())
	}
	if rt.value(t, "ullm_router_retries_total") != 1 {
		t.Fatal("want one retry: the second replica")
	}
}

func TestNoHealthyReplicaIs503(t *testing.T) {
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {})
	rt := route(t, up)
	rt.pool.Replicas()[0].SetHealthy(false)
	resp := post(t, rt.url, "{}")
	e := decodeError(t, read(t, resp))
	if resp.StatusCode != 503 || resp.Header.Get("Retry-After") != "1" ||
		e.Error.Code != "no_replica" || e.Error.Type != "server_error" {
		t.Fatalf("status %d, %+v", resp.StatusCode, e)
	}
	if up.hits.Load() != 0 || rt.value(t, "ullm_router_no_replica_total") != 1 {
		t.Fatal("sent to a down replica, or not counted")
	}
}

func TestAResetBeforeTheHeadersIsRetriedOnAnotherReplica(t *testing.T) {
	reset := serve(t, func(w http.ResponseWriter, r *http.Request) {
		conn, _, _ := w.(http.Hijacker).Hijack()
		conn.(*net.TCPConn).SetLinger(0)
		conn.Close()
	})
	live := serve(t, func(w http.ResponseWriter, r *http.Request) { fmt.Fprint(w, "ok") })
	rt := route(t, reset, live)
	resp := post(t, rt.url, "{}")
	if read(t, resp) != "ok" || resp.Header.Get("X-Ullm-Replica") != live.addr {
		t.Fatalf("status %d from %q", resp.StatusCode, resp.Header.Get("X-Ullm-Replica"))
	}
	if rt.value(t, "ullm_router_retries_total") != 1 ||
		rt.value(t, fmt.Sprintf(`ullm_router_upstream_errors_total{replica="%s"}`, reset.addr)) != 1 {
		t.Fatal("the reset is not counted as a retry and an upstream error")
	}
}

func TestAHeaderTimeoutIs502AndNotRetried(t *testing.T) {
	slow := serve(t, func(w http.ResponseWriter, r *http.Request) {
		select {
		case <-r.Context().Done():
		case <-time.After(5 * time.Second):
		}
	})
	other := serve(t, func(w http.ResponseWriter, r *http.Request) {})
	rt := route(t, slow, other)
	resp := post(t, rt.url, "{}")
	e := decodeError(t, read(t, resp))
	if resp.StatusCode != 502 || e.Error.Code != "upstream_error" || e.Error.Type != "server_error" {
		t.Fatalf("status %d, %+v", resp.StatusCode, e)
	}
	if other.hits.Load() != 0 {
		t.Fatal("retried a replica that is alive but slow")
	}
	if rt.value(t, fmt.Sprintf(`ullm_router_upstream_errors_total{replica="%s"}`, slow.addr)) != 1 {
		t.Fatal("the header timeout is not counted as an upstream error")
	}
}

func sseFailure(t *testing.T, body string) {
	t.Helper()
	var events []string
	for _, block := range strings.Split(strings.TrimSpace(body), "\n\n") {
		events = append(events, strings.TrimPrefix(block, "data: "))
	}
	if events[0] != "one" {
		t.Fatalf("lost the chunk before the failure: %q", body)
	}
	last := events[len(events)-1]
	if strings.Contains(body, "[DONE]") || decodeError(t, last).Error.Code != "upstream_error" {
		t.Fatalf("reply does not end with the error event: %q", body)
	}
}

func TestAStreamThatBreaksEndsWithAnErrorEvent(t *testing.T) {
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, "data: one\n\n")
		w.(http.Flusher).Flush()
		conn, _, _ := w.(http.Hijacker).Hijack()
		conn.(*net.TCPConn).SetLinger(0)
		conn.Close()
	})
	rt := route(t, up)
	resp := post(t, rt.url, "{}")
	sseFailure(t, read(t, resp))
	if rt.value(t, fmt.Sprintf(`ullm_router_upstream_errors_total{replica="%s"}`, up.addr)) != 1 {
		t.Fatal("upstream error not counted")
	}
}

func TestAGapLongerThanTheTimeoutEndsTheStream(t *testing.T) {
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, "data: one\n\n")
		w.(http.Flusher).Flush()
		<-r.Context().Done()
	})
	start := time.Now()
	sseFailure(t, read(t, post(t, route(t, up).url, "{}")))
	if took := time.Since(start); took > 2*time.Second {
		t.Fatalf("took %v with a gap timeout of %v", took, short.Gap)
	}
}

func TestSlowChunksWithinTheGapDoNotEndTheStream(t *testing.T) {
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		for range 4 {
			fmt.Fprint(w, "data: x\n\n")
			w.(http.Flusher).Flush()
			time.Sleep(short.Gap / 2)
		}
		fmt.Fprint(w, "data: [DONE]\n\n")
	})
	if body := read(t, post(t, route(t, up).url, "{}")); !strings.HasSuffix(body, "data: [DONE]\n\n") {
		t.Fatalf("reply %q", body)
	}
}

func TestAClientThatLeavesCancelsTheUpstreamRequest(t *testing.T) {
	cancelled := make(chan struct{})
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, "data: one\n\n")
		w.(http.Flusher).Flush()
		select {
		case <-r.Context().Done():
			close(cancelled)
		case <-time.After(5 * time.Second): // ends the test if the router never cancels
		}
	})
	rt := route(t, up)
	resp, err := http.Post(rt.url+"/v1/chat/completions", "application/json", strings.NewReader("{}"))
	if err != nil {
		t.Fatal(err)
	}
	_, _ = bufio.NewReader(resp.Body).ReadString('\n')
	resp.Body.Close()
	select {
	case <-cancelled:
	case <-time.After(short.Gap / 2):
		t.Fatal("the upstream request outlived its client")
	}
	deadline := time.Now().Add(time.Second)
	for rt.pool.Replicas()[0].InFlight() != 0 {
		if time.Now().After(deadline) {
			t.Fatal("the request stays in flight")
		}
		time.Sleep(time.Millisecond)
	}
	if rt.value(t, fmt.Sprintf(`ullm_router_upstream_errors_total{replica="%s"}`, up.addr)) != 0 {
		t.Fatal("a client that left is not the replica's error")
	}
}

func TestABodyOverTheCapIs400(t *testing.T) {
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {})
	resp := post(t, route(t, up).url, string(bytes.Repeat([]byte("x"), MaxBody+1)))
	e := decodeError(t, read(t, resp))
	if resp.StatusCode != 400 || e.Error.Code != "invalid_value" || e.Error.Type != "invalid_request_error" {
		t.Fatalf("status %d, %+v", resp.StatusCode, e)
	}
	if up.hits.Load() != 0 {
		t.Fatal("forwarded a body over the cap")
	}
}

func TestInFlightCountsARequestUntilItsReplyEnds(t *testing.T) {
	var rt *router
	seen := make(chan int64, 1)
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		seen <- rt.pool.Replicas()[0].InFlight()
	})
	rt = route(t, up)
	read(t, post(t, rt.url, "{}"))
	if n := <-seen; n != 1 {
		t.Fatalf("in flight %d while the replica answered, want 1", n)
	}
	if n := rt.pool.Replicas()[0].InFlight(); n != 0 {
		t.Fatalf("in flight %d after the reply", n)
	}
}

func TestTheForwarded503NamesTheReplicaThatSentIt(t *testing.T) {
	full := serve(t, func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(503) })
	reset := serve(t, func(w http.ResponseWriter, r *http.Request) {
		conn, _, _ := w.(http.Hijacker).Hijack()
		conn.(*net.TCPConn).SetLinger(0)
		conn.Close()
	})
	rt := route(t, full, reset)
	resp := post(t, rt.url, "{}")
	if resp.StatusCode != 503 || resp.Header.Get("X-Ullm-Replica") != full.addr {
		t.Fatalf("status %d from %q, want 503 from %q", resp.StatusCode, resp.Header.Get("X-Ullm-Replica"), full.addr)
	}
	if rt.value(t, fmt.Sprintf(`ullm_router_requests_total{replica="%s"}`, full.addr)) != 1 {
		t.Fatal("the 503 is not counted against the replica that sent it")
	}
}

func TestTheErrorEventStartsOnItsOwnLineAfterAHalfWrittenEvent(t *testing.T) {
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, "data: one\n\ndata: {\"half")
		w.(http.Flusher).Flush()
		conn, _, _ := w.(http.Hijacker).Hijack()
		conn.(*net.TCPConn).SetLinger(0)
		conn.Close()
	})
	body := read(t, post(t, route(t, up).url, "{}"))
	blocks := strings.Split(strings.TrimSuffix(body, "\n\n"), "\n\n")
	last := blocks[len(blocks)-1]
	if !strings.HasPrefix(last, "data: ") || decodeError(t, strings.TrimPrefix(last, "data: ")).Error.Code != "upstream_error" {
		t.Fatalf("the reply does not end with a whole error event: %q", body)
	}
}

func TestABodyThatCannotBeReadIs400AndNotCalledTooLarge(t *testing.T) {
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {})
	rt := route(t, up)
	conn, err := net.Dial("tcp", strings.TrimPrefix(rt.url, "http://"))
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	fmt.Fprint(conn, "POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n")
	resp, err := http.ReadResponse(bufio.NewReader(conn), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	e := decodeError(t, read(t, resp))
	if resp.StatusCode != 400 || e.Error.Code != "invalid_value" || strings.Contains(e.Error.Message, "over") {
		t.Fatalf("status %d, %+v", resp.StatusCode, e)
	}
	if up.hits.Load() != 0 {
		t.Fatal("forwarded a body it could not read")
	}
}

func TestAClientThatLeavesBeforeTheHeadersIsNeitherRetriedNorCounted(t *testing.T) {
	slow := serve(t, func(w http.ResponseWriter, r *http.Request) {
		select {
		case <-r.Context().Done():
		case <-time.After(5 * time.Second):
		}
	})
	other := serve(t, func(w http.ResponseWriter, r *http.Request) {})
	rt := route(t, slow, other)
	client := http.Client{Timeout: short.FirstByte / 10}
	if _, err := client.Post(rt.url+"/v1/chat/completions", "application/json", strings.NewReader("{}")); err == nil {
		t.Fatal("the client did not time out")
	}
	deadline := time.Now().Add(time.Second)
	for rt.pool.Replicas()[0].InFlight() != 0 && time.Now().Before(deadline) {
		time.Sleep(time.Millisecond)
	}
	if other.hits.Load() != 0 || rt.value(t, "ullm_router_retries_total") != 0 {
		t.Fatal("retried a request whose client left")
	}
	if rt.value(t, fmt.Sprintf(`ullm_router_upstream_errors_total{replica="%s"}`, slow.addr)) != 0 {
		t.Fatal("a client that left is not the replica's error")
	}
}

type timeoutErr struct{}

func (timeoutErr) Error() string   { return "i/o timeout" }
func (timeoutErr) Timeout() bool   { return true }
func (timeoutErr) Temporary() bool { return true }

func TestADialTimeoutIsNotAHeaderTimeout(t *testing.T) {
	dial := &net.OpError{Op: "dial", Net: "tcp", Err: timeoutErr{}}
	if isHeaderTimeout(fmt.Errorf("post: %w", dial)) {
		t.Fatal("a dial timeout would get 502 instead of a retry")
	}
	if !isHeaderTimeout(fmt.Errorf("post: %w", timeoutErr{})) {
		t.Fatal("a timeout after the dial is not a header timeout")
	}
}

func TestASlowClientIsNotTimedAsTheReplica(t *testing.T) {
	big := strings.Repeat("x", 8<<20) // more than the socket buffers hold, so the router's write blocks
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprintf(w, "data: %s\n\ndata: [DONE]\n\n", big)
	})
	resp := post(t, route(t, up).url, "{}")
	time.Sleep(3 * short.Gap)
	if body := read(t, resp); !strings.HasSuffix(body, "data: [DONE]\n\n") {
		t.Fatalf("a client that read late lost its reply: ends %q", body[max(0, len(body)-200):])
	}
}

func TestHopByHopHeadersAreNotForwarded(t *testing.T) {
	up := serve(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Proxy-Authorization") != "" || r.Header.Get("Te") != "" {
			t.Errorf("forwarded hop-by-hop request headers %v", r.Header)
		}
		w.Header().Set("Proxy-Authenticate", "Basic")
		w.Header().Set("X-Kept", "1")
	})
	req, _ := http.NewRequest(http.MethodPost, route(t, up).url+"/v1/chat/completions", strings.NewReader("{}"))
	req.Header.Set("Proxy-Authorization", "Basic abc")
	req.Header.Set("Te", "trailers")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.Header.Get("Proxy-Authenticate") != "" || resp.Header.Get("X-Kept") != "1" {
		t.Fatalf("reply headers %v", resp.Header)
	}
}

// onTrial routes to up with its breaker half-open, so the next request is its trial and the
// breaker's state after it names the attempt's outcome.
func onTrial(t *testing.T, up *upstream) *router {
	t.Helper()
	rt := routeWith(t, routing.Breaker{Failures: 1, Cooldown: time.Nanosecond}, up)
	l, _ := rt.pool.Pick(nil, nil)
	l.Done(routing.Failed)
	time.Sleep(time.Millisecond)
	return rt
}

var outcomeOf = map[routing.State]string{routing.Closed: "Succeeded", routing.Open: "Failed", routing.HalfOpen: "NoVerdict"}

// outcome waits for the attempt to end and names its outcome.
func (r *router) outcome(t *testing.T) string {
	t.Helper()
	rep := r.pool.Replicas()[0]
	deadline := time.Now().Add(2 * time.Second)
	for rep.InFlight() != 0 {
		if time.Now().After(deadline) {
			t.Fatal("the attempt did not end")
		}
		time.Sleep(time.Millisecond)
	}
	return outcomeOf[rep.Breaker()]
}

func sse(events ...string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream; charset=utf-8")
		for _, e := range events {
			fmt.Fprintf(w, "data: %s\n\n", e)
		}
	}
}

func status(code int, body string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(code)
		fmt.Fprint(w, body)
	}
}

func hangUp(w http.ResponseWriter, r *http.Request) {
	conn, _, _ := w.(http.Hijacker).Hijack()
	conn.(*net.TCPConn).SetLinger(0)
	conn.Close()
}

func TestEachAttemptReportsItsOutcome(t *testing.T) {
	engineFailed := `{"error":{"message":"the engine failed this request","type":"server_error","param":null,"code":"engine_unavailable"}}`
	queueFull := `{"error":{"message":"too many open requests","type":"server_error","param":null,"code":"queue_full"}}`
	for _, c := range []struct {
		name string
		h    http.HandlerFunc
		want string
	}{
		{"a JSON reply", status(200, `{"ok":true}`), "Succeeded"},
		{"a stream that ends with [DONE]", sse("one", "[DONE]"), "Succeeded"},
		{"a client error, which the engine answers before its engine thread", status(400, `{"error":{"code":"invalid_value"}}`), "NoVerdict"},
		{"a 500", status(500, "Internal Server Error"), "Failed"},
		{"a 503 engine_unavailable", status(503, engineFailed), "Failed"},
		{"a 503 that is not C1's error", status(503, "busy"), "Failed"},
		{"a 503 queue_full", status(503, queueFull), "NoVerdict"},
		{"a stream that ends with the engine's error event", sse("one", engineFailed), "Failed"},
		{"a stream that ends with no event", sse(), "Failed"},
		{"a stream cut mid-reply", func(w http.ResponseWriter, r *http.Request) {
			sse("one")(w, r)
			w.(http.Flusher).Flush()
			hangUp(w, r)
		}, "Failed"},
		{"a JSON reply cut short", func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Content-Length", "100")
			fmt.Fprint(w, `{"ok"`)
			w.(http.Flusher).Flush()
			hangUp(w, r)
		}, "Failed"},
		{"a reset before the headers", hangUp, "Failed"},
	} {
		t.Run(c.name, func(t *testing.T) {
			rt := onTrial(t, serve(t, c.h))
			_, _ = io.ReadAll(post(t, rt.url, "{}").Body) // a reply cut short is the client's error too
			if got := rt.outcome(t); got != c.want {
				t.Fatalf("outcome %s, want %s", got, c.want)
			}
		})
	}
}

func TestARefusedDialIsAFailure(t *testing.T) {
	rt := onTrial(t, refused(t))
	read(t, post(t, rt.url, "{}"))
	if got := rt.outcome(t); got != "Failed" {
		t.Fatalf("outcome %s", got)
	}
}

func TestAHeaderTimeoutIsAFailure(t *testing.T) {
	rt := onTrial(t, serve(t, func(w http.ResponseWriter, r *http.Request) { hold(r) }))
	read(t, post(t, rt.url, "{}"))
	if got := rt.outcome(t); got != "Failed" {
		t.Fatalf("outcome %s", got)
	}
}

func TestAGapTimeoutIsAFailure(t *testing.T) {
	rt := onTrial(t, serve(t, func(w http.ResponseWriter, r *http.Request) {
		sse("one")(w, r)
		w.(http.Flusher).Flush()
		hold(r)
	}))
	read(t, post(t, rt.url, "{}"))
	if got := rt.outcome(t); got != "Failed" {
		t.Fatalf("outcome %s", got)
	}
}

func TestAClientThatLeavesGivesNoVerdict(t *testing.T) {
	for _, c := range []struct {
		name    string
		midBody bool
	}{{"before the headers", false}, {"mid-reply", true}} {
		t.Run(c.name, func(t *testing.T) {
			rt := onTrial(t, serve(t, func(w http.ResponseWriter, r *http.Request) {
				if c.midBody {
					sse("one")(w, r)
					w.(http.Flusher).Flush()
				}
				hold(r)
			}))
			client := http.Client{Timeout: short.Gap / 2}
			if resp, err := client.Post(rt.url+"/v1/chat/completions", "application/json", strings.NewReader("{}")); err == nil {
				_, err = io.ReadAll(resp.Body)
				resp.Body.Close()
				if err == nil {
					t.Fatal("the client did not time out")
				}
			}
			if got := rt.outcome(t); got != "NoVerdict" {
				t.Fatalf("outcome %s", got)
			}
		})
	}
}

// hold keeps the reply open until the router drops it, or 5 s ends the test. Go's server
// watches the connection only once the request body is read.
func hold(r *http.Request) {
	_, _ = io.Copy(io.Discard, r.Body)
	select {
	case <-r.Context().Done():
	case <-time.After(5 * time.Second):
	}
}

// partial503 sends a 503's headers and half its body, then holds the reply open.
func partial503(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Content-Length", "200")
	w.WriteHeader(503)
	fmt.Fprint(w, `{"error":{"code":"queue_full"`)
	w.(http.Flusher).Flush()
	hold(r)
}

func TestAClientThatLeavesDuringA503BodyGivesNoVerdict(t *testing.T) {
	rt := onTrial(t, serve(t, partial503))
	client := http.Client{Timeout: short.Gap / 2}
	if _, err := client.Post(rt.url+"/v1/chat/completions", "application/json", strings.NewReader("{}")); err == nil {
		t.Fatal("the client did not time out")
	}
	if got := rt.outcome(t); got != "NoVerdict" {
		t.Fatalf("outcome %s", got)
	}
}

func TestA503BodyThatStallsIsCutByTheGapAndIsAFailure(t *testing.T) {
	rt := onTrial(t, serve(t, partial503))
	start := time.Now()
	resp := post(t, rt.url, "{}")
	e := decodeError(t, read(t, resp))
	if resp.StatusCode != 503 || e.Error.Code != "no_replica" {
		t.Fatalf("status %d, %+v: a cut 503 must not reach the client", resp.StatusCode, e)
	}
	if took := time.Since(start); took > 2*time.Second {
		t.Fatalf("took %v with a gap timeout of %v", took, short.Gap)
	}
	if got := rt.outcome(t); got != "Failed" {
		t.Fatalf("outcome %s", got)
	}
}

// The engine answers GET /v1/models without its engine thread, so the reply says nothing of it.
func TestModelsGivesNoVerdict(t *testing.T) {
	for _, h := range []http.HandlerFunc{status(200, `{"data":[]}`), status(500, "Internal Server Error")} {
		rt := onTrial(t, serve(t, h))
		resp, err := http.Get(rt.url + "/v1/models")
		if err != nil {
			t.Fatal(err)
		}
		read(t, resp)
		resp.Body.Close()
		if got := rt.outcome(t); got != "NoVerdict" {
			t.Fatalf("GET /v1/models answered %d: outcome %s", resp.StatusCode, got)
		}
	}
}

type recorded struct {
	mu     sync.Mutex
	bodies []string
}

func (r *recorded) record(_ time.Time, body []byte) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.bodies = append(r.bodies, string(body))
}

func TestEachChatRequestIsRecordedOnceBeforeRoutingAndModelsIsNot(t *testing.T) {
	dead := refused(t)
	ok := serve(t, func(w http.ResponseWriter, r *http.Request) { w.Write([]byte(`{}`)) })
	pool := routing.NewPool([]string{dead.addr, ok.addr}, routing.DefaultBreaker, routing.PrefixAware)
	for _, r := range pool.Replicas() {
		r.SetHealthy(true)
	}
	rec := &recorded{}
	srv := httptest.NewServer(New(pool, metrics.New(pool), short, &decisions{}, noop.NewTracerProvider().Tracer(""), rec.record))
	t.Cleanup(srv.Close)

	body := `{"model":"m","messages":[{"role":"user","content":"hi"}]}`
	if resp := post(t, srv.URL, body); resp.StatusCode != 200 {
		t.Fatalf("status %d", resp.StatusCode)
	}
	resp, err := http.Get(srv.URL + "/v1/models")
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	for _, r := range pool.Replicas() {
		r.SetHealthy(false)
	}
	if resp := post(t, srv.URL, `{"messages":[]}`); resp.StatusCode != 503 {
		t.Fatalf("no replica: status %d", resp.StatusCode)
	}

	rec.mu.Lock()
	defer rec.mu.Unlock()
	if want := []string{body, `{"messages":[]}`}; fmt.Sprint(rec.bodies) != fmt.Sprint(want) {
		t.Fatalf("recorded %q, want %q", rec.bodies, want)
	}
}
