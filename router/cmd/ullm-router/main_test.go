package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/health"
	"github.com/kabir-fx/uLLM/router/internal/metrics"
	"github.com/kabir-fx/uLLM/router/internal/proxy"
	"github.com/kabir-fx/uLLM/router/internal/routing"
	"github.com/kabir-fx/uLLM/router/internal/telemetry"
	"go.opentelemetry.io/otel/trace/noop"
)

func handlerFor(t *testing.T, addrs ...string) (http.Handler, *routing.Pool) {
	t.Helper()
	pool := routing.NewPool(addrs, routing.DefaultBreaker, routing.PrefixAware)
	m := metrics.New(pool)
	return newHandler(pool, m, proxy.DefaultTimeouts, noop.NewTracerProvider().Tracer(""), telemetry.Start(t.Context(), pool, http.DefaultClient, m), nil), pool
}

func do(h http.Handler, method, host, path string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, path, nil)
	req.Host = host
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func TestOnlyLocalHostNamesAreServed(t *testing.T) {
	h, _ := handlerFor(t, "127.0.0.1:8001")
	for host, want := range map[string]int{
		"127.0.0.1:8000":            200,
		"localhost:8000":            200,
		"localhost":                 200,
		"evil.test":                 400,
		"127.0.0.1.evil.test":       400,
		"host.docker.internal:8000": 400,
		"localhost:8000.evil.test":  400,
		"host.docker.internal.evil": 400,
	} {
		if got := do(h, http.MethodGet, host, "/health").Code; got != want {
			t.Errorf("GET /health with Host %q: %d, want %d", host, got, want)
		}
	}
}

func TestDockerReachesGetMetricsOnly(t *testing.T) {
	h, _ := handlerFor(t, "127.0.0.1:8001")
	if got := do(h, http.MethodGet, "host.docker.internal:8000", "/metrics").Code; got != 200 {
		t.Fatalf("scrape from Docker: %d", got)
	}
	for _, path := range []string{"/metrics/", "/health", "/v1/models"} {
		if got := do(h, http.MethodGet, "host.docker.internal:8000", path).Code; got != 400 {
			t.Errorf("GET %s as host.docker.internal: %d, want 400", path, got)
		}
	}
	if got := do(h, http.MethodPost, "host.docker.internal:8000", "/metrics").Code; got != 400 {
		t.Errorf("POST /metrics as host.docker.internal: %d, want 400", got)
	}
}

func TestHealthListsEachReplica(t *testing.T) {
	h, pool := handlerFor(t, "127.0.0.1:8001", "127.0.0.1:8002")
	pool.Replicas()[1].SetHealthy(true)
	for range routing.DefaultBreaker.Failures {
		l, _ := pool.Pick(nil, nil)
		l.Done(routing.Failed)
	}
	rec := do(h, http.MethodGet, "127.0.0.1:8000", "/health")
	var got struct {
		Replicas []struct {
			Addr     string `json:"addr"`
			Healthy  bool   `json:"healthy"`
			InFlight int64  `json:"in_flight"`
			Breaker  string `json:"breaker"`
		} `json:"replicas"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil {
		t.Fatal(err)
	}
	if len(got.Replicas) != 2 || got.Replicas[0].Healthy || !got.Replicas[1].Healthy ||
		got.Replicas[1].Addr != "127.0.0.1:8002" ||
		got.Replicas[0].Breaker != "closed" || got.Replicas[1].Breaker != "open" {
		t.Fatalf("health %s", rec.Body.String())
	}
}

func TestMetricsAreServedInTheTextFormat(t *testing.T) {
	h, _ := handlerFor(t, "127.0.0.1:8001")
	rec := do(h, http.MethodGet, "127.0.0.1:8000", "/metrics")
	if rec.Header().Get("Content-Type") != metrics.ContentType ||
		!strings.Contains(rec.Body.String(), `ullm_router_replica_healthy{replica="127.0.0.1:8001"} 0`) {
		t.Fatalf("%s\n%s", rec.Header(), rec.Body.String())
	}
}

func TestOtherRoutesAreNotProxied(t *testing.T) {
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("proxied %s %s", r.Method, r.URL.Path)
	}))
	defer up.Close()
	h, pool := handlerFor(t, strings.TrimPrefix(up.URL, "http://"))
	pool.Replicas()[0].SetHealthy(true)
	for _, c := range []struct{ method, path string }{
		{http.MethodGet, "/v1/chat/completions"},
		{http.MethodPost, "/v1/models"},
		{http.MethodPost, "/telemetry/stream"},
		{http.MethodGet, "/admin"},
	} {
		if got := do(h, c.method, "127.0.0.1:8000", c.path).Code; got != 404 && got != 405 {
			t.Errorf("%s %s: %d", c.method, c.path, got)
		}
	}
}

func TestReplicaAddressesMustBeLocal(t *testing.T) {
	for _, args := range [][]string{
		{"--replica", "10.0.0.1:8001"},
		{"--replica", "127.0.0.1"},
		{"--replica", "127.0.0.1:0"},
		{"--replica", "127.0.0.1:70000"},
		{"--replica", `localhost:80"x`},
		{"--port", "0"},
		{"--health-interval", "0s"},
		{"--nope"},
	} {
		var stderr strings.Builder
		if code := run(args, &stderr); code != 2 {
			t.Errorf("%v: exit %d, want 2", args, code)
		}
	}
}

func TestTheDefaultsAreThePortTableAndR2sInterval(t *testing.T) {
	cfg, err := parse(nil, io.Discard)
	if err != nil {
		t.Fatal(err)
	}
	want := []string{"127.0.0.1:8001", "127.0.0.1:8002", "127.0.0.1:8003"}
	if strings.Join(cfg.replicas, " ") != strings.Join(want, " ") || cfg.port != 8000 || cfg.interval != 2*time.Second ||
		cfg.policy != routing.PrefixAware {
		t.Fatalf("%+v", cfg)
	}
}

func TestThePolicyFlagNamesAPolicy(t *testing.T) {
	cfg, err := parse([]string{"--policy", "round-robin"}, io.Discard)
	if err != nil || cfg.policy != routing.RoundRobin {
		t.Fatalf("%+v, %v", cfg, err)
	}
	if _, err := parse([]string{"--policy", "least-load"}, io.Discard); err == nil {
		t.Fatal("accepted a policy that does not exist")
	}
}

func TestAReplicaListedTwiceOrOnTheRoutersPortIsRefused(t *testing.T) {
	for _, args := range [][]string{
		{"--replica", "127.0.0.1:8001", "--replica", "127.0.0.1:8001"},
		{"--replica", "127.0.0.1:8001", "--replica", "localhost:8001"},
		{"--port", "8001", "--replica", "127.0.0.1:8001"},
		{"--replica", "localhost:8000"},
		{"--replica", "127.0.0.1:08000"},
		{"--replica", "127.0.0.1:8001", "--replica", "127.0.0.1:08001"},
	} {
		if _, err := parse(args, io.Discard); err == nil {
			t.Errorf("%v: accepted", args)
		}
	}
}

func TestHostNamesMatchWithoutCaseAsTheEngines(t *testing.T) {
	h, _ := handlerFor(t, "127.0.0.1:8001")
	if got := do(h, http.MethodGet, "LocalHost:8000", "/health").Code; got != 200 {
		t.Errorf("GET /health as LocalHost: %d, want 200", got)
	}
	if got := do(h, http.MethodGet, "Host.Docker.Internal:8000", "/metrics").Code; got != 200 {
		t.Errorf("GET /metrics as Host.Docker.Internal: %d, want 200", got)
	}
}

// R3: health checks pass, real requests fail. The breaker takes the replica out after its
// failures in a row, lets one trial through per cooldown, and brings it back once one succeeds.
func TestAReplicaThatPassesHealthButFailsRequestsLosesItsTraffic(t *testing.T) {
	var serving atomic.Bool
	var badHits atomic.Int64
	bad := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/health" || r.URL.Path == "/telemetry/stream" { // the router's own reads, not routed requests
			return
		}
		badHits.Add(1)
		if !serving.Load() {
			http.Error(w, "Internal Server Error", 500)
		}
	}))
	defer bad.Close()
	good := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {}))
	defer good.Close()

	b := routing.Breaker{Failures: routing.DefaultBreaker.Failures, Cooldown: 300 * time.Millisecond}
	pool := routing.NewPool([]string{strings.TrimPrefix(bad.URL, "http://"), strings.TrimPrefix(good.URL, "http://")}, b, routing.PrefixAware)
	ctx, stop := context.WithCancel(context.Background())
	checked := make(chan struct{})
	go func() { health.Run(ctx, pool, 50*time.Millisecond, &http.Client{}); close(checked) }()
	defer func() { stop(); <-checked }()
	m := metrics.New(pool)
	router := httptest.NewServer(newHandler(pool, m, proxy.DefaultTimeouts, noop.NewTracerProvider().Tracer(""), telemetry.Start(ctx, pool, http.DefaultClient, m), nil))
	defer router.Close()
	for !pool.Replicas()[0].Healthy() || !pool.Replicas()[1].Healthy() {
		time.Sleep(5 * time.Millisecond)
	}

	ask := func(n int) (failed int) {
		for range n {
			resp, err := http.Post(router.URL+"/v1/chat/completions", "application/json", strings.NewReader("{}"))
			if err != nil {
				t.Fatal(err)
			}
			_, _ = io.Copy(io.Discard, resp.Body)
			resp.Body.Close()
			if resp.StatusCode == 500 {
				failed++
			}
		}
		return failed
	}
	breaker := func() string {
		resp, err := http.Get(router.URL + "/health")
		if err != nil {
			t.Fatal(err)
		}
		defer resp.Body.Close()
		var h struct {
			Replicas []struct {
				Breaker string `json:"breaker"`
			} `json:"replicas"`
		}
		if err := json.NewDecoder(resp.Body).Decode(&h); err != nil {
			t.Fatal(err)
		}
		return h.Replicas[0].Breaker
	}
	check := func(stage string, failed, wantFailed int, wantHits int64, wantBreaker string) {
		t.Helper()
		if failed != wantFailed || badHits.Load() != wantHits || breaker() != wantBreaker {
			t.Fatalf("%s: %d replies of 500, %d requests to the bad replica, breaker %s; want %d, %d, %s",
				stage, failed, badHits.Load(), breaker(), wantFailed, wantHits, wantBreaker)
		}
	}

	failures := b.Failures
	check("closed", ask(4*failures), failures, int64(failures), "open")
	time.Sleep(b.Cooldown)
	check("after a cooldown", ask(4), 1, int64(failures+1), "open")
	serving.Store(true)
	time.Sleep(b.Cooldown)
	check("serving again", ask(4), 0, int64(failures+3), "closed")
	if !pool.Replicas()[0].Healthy() {
		t.Fatal("the health checks took the replica down, so the breaker was not tested alone")
	}
}

func TestRecordRefusesAnExistingFile(t *testing.T) {
	path := filepath.Join(t.TempDir(), "trace.jsonl")
	if err := os.WriteFile(path, []byte("an earlier trace\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	var stderr strings.Builder
	if code := run([]string{"--port", "18999", "--record", path}, &stderr); code != 2 {
		t.Fatalf("exit %d, want 2; stderr %q", code, stderr.String())
	}
	if got, _ := os.ReadFile(path); string(got) != "an earlier trace\n" {
		t.Fatalf("the earlier trace changed: %q", got)
	}
	if !strings.Contains(stderr.String(), "file exists") {
		t.Fatalf("stderr %q does not name the cause", stderr.String())
	}
}

func TestTheTelemetryStreamIsServed(t *testing.T) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	refused := l.Addr().String() // closed, so no replica's hello comes before the router's frame
	l.Close()
	h, _ := handlerFor(t, refused)
	srv := httptest.NewServer(h)
	defer srv.Close()
	resp, err := http.Get(srv.URL + "/telemetry/stream")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	line, err := bufio.NewReader(resp.Body).ReadString('\n')
	if err != nil || !strings.HasPrefix(line, `data: {"v":1,"replica":"router"`) {
		t.Fatalf("first line %q, %v; want the router's frame", line, err)
	}
}

func TestTheTerminalMayCallTheRouterFromItsOrigin(t *testing.T) {
	h, _ := handlerFor(t, "127.0.0.1:8001")
	preflight := func(origin string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodOptions, "/v1/chat/completions", nil)
		req.Host = "127.0.0.1:8000"
		req.Header.Set("Origin", origin)
		req.Header.Set("Access-Control-Request-Method", "POST")
		req.Header.Set("Access-Control-Request-Headers", "content-type")
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec
	}
	for _, origin := range []string{"http://127.0.0.1:5173", "http://localhost:5173"} {
		rec := preflight(origin)
		got := rec.Header()
		if rec.Code != http.StatusNoContent || got.Get("Access-Control-Allow-Origin") != origin ||
			!strings.Contains(got.Get("Access-Control-Allow-Methods"), "POST") ||
			!strings.Contains(got.Get("Access-Control-Allow-Headers"), "content-type") {
			t.Errorf("preflight from %s: %d %v", origin, rec.Code, got)
		}
	}
	if rec := preflight("http://evil.test"); rec.Header().Get("Access-Control-Allow-Origin") != "" {
		t.Errorf("another origin was allowed: %v", rec.Header())
	}
	req := httptest.NewRequest(http.MethodGet, "/health", nil)
	req.Host = "127.0.0.1:8000"
	req.Header.Set("Origin", "http://127.0.0.1:5173")
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Header().Get("Access-Control-Allow-Origin") != "http://127.0.0.1:5173" || rec.Header().Get("Vary") != "Origin" {
		t.Errorf("GET from the terminal: %v", rec.Header())
	}
}

func TestTheOtlpEndpointIsAnHTTPCollectorBaseURL(t *testing.T) {
	cfg, err := parse([]string{"--otlp-endpoint", "http://127.0.0.1:4318"}, io.Discard)
	if err != nil || cfg.otlp != "http://127.0.0.1:4318" {
		t.Fatalf("%+v, %v", cfg, err)
	}
	if cfg, _ := parse(nil, io.Discard); cfg.otlp != "" {
		t.Errorf("tracing is on by default: %q", cfg.otlp)
	}
	for _, bad := range []string{"127.0.0.1:4318", "ftp://127.0.0.1:4318", "http://", "http://127.0.0.1:4318/v1/traces", "http://127.0.0.1:4318?x=1", "http://127.0.0.1:4318?", "http://127.0.0.1:4318#x", "http://user:pw@127.0.0.1:4318"} {
		if _, err := parse([]string{"--otlp-endpoint", bad}, io.Discard); err == nil {
			t.Errorf("%q: accepted", bad)
		}
	}
}

// With ULLM_ROUTER_ARGS set, the test binary is the router: TestAFailedTraceWriteExitsOne runs it so.
func TestMain(m *testing.M) {
	if args := os.Getenv("ULLM_ROUTER_ARGS"); args != "" {
		os.Exit(run(strings.Fields(args), os.Stderr))
	}
	os.Exit(m.Run())
}

func TestAFailedTraceWriteExitsOne(t *testing.T) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := l.Addr().(*net.TCPAddr).Port
	l.Close()
	trace := filepath.Join(t.TempDir(), "trace.jsonl")
	// A file size limit of 0 makes the first trace write fail with EFBIG; Go ignores SIGXFSZ.
	cmd := exec.Command("sh", "-c", `ulimit -f 0; exec "$0"`, os.Args[0])
	cmd.Env = append(os.Environ(), "ULLM_ROUTER_ARGS=--port "+strconv.Itoa(port)+" --replica 127.0.0.1:1 --record "+trace)
	var stderr strings.Builder
	cmd.Stderr = &stderr
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	base := "http://127.0.0.1:" + strconv.Itoa(port)
	deadline := time.Now().Add(10 * time.Second)
	for {
		resp, err := http.Get(base + "/health")
		if err == nil {
			resp.Body.Close()
			break
		}
		if time.Now().After(deadline) {
			_ = cmd.Process.Kill()
			t.Fatalf("the router never listened: %s", stderr.String())
		}
		time.Sleep(50 * time.Millisecond)
	}
	resp, err := http.Post(base+"/v1/chat/completions", "application/json", strings.NewReader(`{"messages":[]}`))
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if err := cmd.Process.Signal(syscall.SIGTERM); err != nil {
		t.Fatal(err)
	}
	err = cmd.Wait()
	var exit *exec.ExitError
	if !errors.As(err, &exit) || exit.ExitCode() != 1 {
		t.Fatalf("exit %v, want 1; stderr %q", err, stderr.String())
	}
	if !strings.Contains(stderr.String(), "the record is incomplete") {
		t.Fatalf("stderr %q does not say the record is incomplete", stderr.String())
	}
}
