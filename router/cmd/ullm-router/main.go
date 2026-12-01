// Command ullm-router sends OpenAI requests to the engine replicas, checks their health,
// and exports its own metrics (roadmap 6.7, decision 0045).
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/health"
	"github.com/kabir-fx/uLLM/router/internal/metrics"
	"github.com/kabir-fx/uLLM/router/internal/proxy"
	"github.com/kabir-fx/uLLM/router/internal/record"
	"github.com/kabir-fx/uLLM/router/internal/routing"
	"github.com/kabir-fx/uLLM/router/internal/telemetry"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/trace"
	"go.opentelemetry.io/otel/trace/noop"
)

// ShutdownGrace bounds how long open replies may run after a stop signal, as `ullm serve`'s.
const ShutdownGrace = 5 * time.Second

var (
	localHost  = regexp.MustCompile(`(?i)^(127\.0\.0\.1|localhost)(:\d+)?$`)
	dockerHost = regexp.MustCompile(`(?i)^host\.docker\.internal(:\d+)?$`)
	localAddr  = regexp.MustCompile(`^(127\.0\.0\.1|localhost):(\d{1,5})$`)
)

type config struct {
	port     int
	replicas []string
	interval time.Duration
	otlp     string // a collector's base URL; "" sends no spans
	record   string
	policy   routing.Policy
}

type addrs []string

func (a *addrs) String() string { return strings.Join(*a, ",") }

func (a *addrs) Set(v string) error {
	m := localAddr.FindStringSubmatch(v)
	if m == nil {
		return fmt.Errorf("%q is not 127.0.0.1:<port> or localhost:<port>", v)
	}
	if p, _ := strconv.Atoi(m[2]); p < 1 || p > 65535 {
		return fmt.Errorf("port %s is out of range", m[2])
	}
	*a = append(*a, v)
	return nil
}

func parse(args []string, stderr io.Writer) (config, error) {
	fs := flag.NewFlagSet("ullm-router", flag.ContinueOnError)
	fs.SetOutput(stderr)
	var replicas addrs
	port := fs.Int("port", 8000, "port on 127.0.0.1")
	fs.Var(&replicas, "replica", "a replica, 127.0.0.1:<port>; repeat for each (default the three on 8001 to 8003)")
	interval := fs.Duration("health-interval", 2*time.Second, "time between health checks of a replica")
	otlp := fs.String("otlp-endpoint", "", "send traces as OTLP/HTTP to this collector, such as http://127.0.0.1:4318")
	record := fs.String("record", "", "a new file to write each chat request's body and arrival to, for workload D; it holds prompt text")
	policyName := fs.String("policy", routing.PrefixAware.String(), "how to pick a replica: prefix, or round-robin for the routing benchmark's baseline")
	if err := fs.Parse(args); err != nil {
		return config{}, err
	}
	if *port < 1 || *port > 65535 {
		return config{}, fmt.Errorf("--port %d is out of range", *port)
	}
	if *interval <= 0 {
		return config{}, errors.New("--health-interval must be positive")
	}
	policy, err := routing.ParsePolicy(*policyName)
	if err != nil {
		return config{}, fmt.Errorf("--policy: %w", err)
	}
	if *otlp != "" {
		// The exporter keeps its default endpoint for a URL it cannot read, so it is read here.
		u, err := url.Parse(*otlp)
		if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" || strings.Trim(u.Path, "/") != "" || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" || u.User != nil {
			return config{}, fmt.Errorf("--otlp-endpoint %q is not a collector's base URL, such as http://127.0.0.1:4318", *otlp)
		}
	}
	if len(replicas) == 0 {
		replicas = addrs{"127.0.0.1:8001", "127.0.0.1:8002", "127.0.0.1:8003"}
	}
	// Every address is local, so the port alone names a process. A replica on the router's
	// own port would forward each request to itself.
	ports := map[int]bool{*port: true}
	for _, r := range replicas {
		_, digits, _ := net.SplitHostPort(r)
		p, _ := strconv.Atoi(digits) // Set checked the digits
		if ports[p] {
			return config{}, fmt.Errorf("--replica %s: port %d is the router's or another replica's", r, p)
		}
		ports[p] = true
	}
	return config{port: *port, replicas: replicas, interval: *interval, otlp: *otlp, record: *record, policy: policy}, nil
}

// tracerProvider sends the router's spans to the collector at endpoint in batches from its
// own goroutine, or sends none when endpoint is "". Shutting it down sends what is left.
func tracerProvider(ctx context.Context, endpoint, instance string) (trace.TracerProvider, func(context.Context) error, error) {
	if endpoint == "" {
		return noop.NewTracerProvider(), func(context.Context) error { return nil }, nil
	}
	exporter, err := otlptracehttp.New(ctx, otlptracehttp.WithEndpointURL(strings.TrimRight(endpoint, "/")+"/v1/traces"))
	if err != nil {
		return nil, nil, err
	}
	tp := sdktrace.NewTracerProvider(
		sdktrace.WithBatcher(exporter),
		sdktrace.WithSampler(sdktrace.ParentBased(sdktrace.AlwaysSample())),
		sdktrace.WithResource(resource.NewSchemaless(
			attribute.String("service.name", "ullm-router"),
			attribute.String("service.instance.id", instance),
		)),
	)
	return tp, tp.Shutdown, nil
}

func newHandler(pool *routing.Pool, m *metrics.Router, t proxy.Timeouts, tracer trace.Tracer, fan *telemetry.Fan, rec func(time.Time, []byte)) http.Handler {
	mux := http.NewServeMux()
	forward := proxy.New(pool, m, t, fan, tracer, rec)
	mux.Handle("POST /v1/chat/completions", forward)
	mux.Handle("GET /v1/models", forward)
	mux.Handle("GET /telemetry/stream", fan)
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, r *http.Request) {
		type replica struct {
			Addr     string `json:"addr"`
			Healthy  bool   `json:"healthy"`
			InFlight int64  `json:"in_flight"`
			Breaker  string `json:"breaker"`
		}
		var out struct {
			Replicas []replica `json:"replicas"`
		}
		for _, r := range pool.Replicas() {
			out.Replicas = append(out.Replicas, replica{r.Addr, r.Healthy(), r.InFlight(), r.Breaker().String()})
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(out)
	})
	mux.HandleFunc("GET /metrics", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", metrics.ContentType)
		m.Render(w)
	})
	return localOnly(terminal(mux))
}

// terminalOrigins are the terminal's dev server, as the engine allows them (decision 0050).
var terminalOrigins = []string{"http://localhost:5173", "http://127.0.0.1:5173"}

// terminal lets the terminal's page read the router's replies, as the engine's CORS does,
// and answers its preflight for a JSON POST.
func terminal(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		origin := r.Header.Get("Origin")
		if !slices.Contains(terminalOrigins, origin) {
			next.ServeHTTP(w, r)
			return
		}
		w.Header().Set("Access-Control-Allow-Origin", origin)
		w.Header().Add("Vary", "Origin")
		if r.Method == http.MethodOptions && r.Header.Get("Access-Control-Request-Method") != "" {
			w.Header().Set("Access-Control-Allow-Methods", "GET, POST")
			w.Header().Set("Access-Control-Allow-Headers", "content-type")
			w.WriteHeader(http.StatusNoContent)
			return
		}
		next.ServeHTTP(w, r)
	})
}

// localOnly refuses a Host other than the loopback names, so a page that rebinds a DNS name
// to 127.0.0.1 cannot reach the router. Prometheus in Docker may read GET /metrics (decision 0029).
func localOnly(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		scrape := r.Method == http.MethodGet && r.URL.Path == "/metrics" && dockerHost.MatchString(r.Host)
		if !localHost.MatchString(r.Host) && !scrape {
			http.Error(w, "Invalid host header", http.StatusBadRequest)
			return
		}
		next.ServeHTTP(w, r)
	})
}

func run(args []string, stderr io.Writer) int {
	cfg, err := parse(args, stderr)
	if err != nil {
		if !errors.Is(err, flag.ErrHelp) {
			fmt.Fprintln(stderr, "ullm-router:", err)
		}
		return 2
	}
	pool := routing.NewPool(cfg.replicas, routing.DefaultBreaker, cfg.policy)
	m := metrics.New(pool)
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	addr := net.JoinHostPort("127.0.0.1", strconv.Itoa(cfg.port))
	tracers, shutdownTracing, err := tracerProvider(ctx, cfg.otlp, addr)
	if err != nil {
		fmt.Fprintln(stderr, "ullm-router:", err)
		return 1
	}

	var rec *record.Recorder
	var recordFunc func(time.Time, []byte)
	if cfg.record != "" {
		rec, err = record.Open(cfg.record, time.Now(), stderr)
		if err != nil {
			fmt.Fprintln(stderr, "ullm-router: --record:", err)
			return 2
		}
		recordFunc = rec.Record
		fmt.Fprintf(stderr, "ullm-router: recording request bodies to %s; the file holds prompt text\n", cfg.record)
	}

	checks := &http.Client{Transport: &http.Transport{DialContext: (&net.Dialer{Timeout: time.Second}).DialContext}}
	fan := telemetry.Start(ctx, pool, checks, m)
	healthDone := make(chan struct{})
	go func() { health.Run(ctx, pool, cfg.interval, checks); close(healthDone) }()

	// Local only (rule 13): no option binds another address.
	srv := &http.Server{
		Addr:              addr,
		Handler:           newHandler(pool, m, proxy.DefaultTimeouts, tracers.Tracer("ullm-router"), fan, recordFunc),
		ReadHeaderTimeout: 10 * time.Second,
	}
	served := make(chan error, 1)
	go func() { served <- srv.ListenAndServe() }()
	fmt.Fprintf(stderr, "ullm-router: listening on http://%s, replicas %s\n", srv.Addr, strings.Join(cfg.replicas, " "))

	code := 0
	select {
	case err := <-served:
		fmt.Fprintln(stderr, "ullm-router:", err)
		code = 1
		stop()
	case <-ctx.Done():
		grace, cancel := context.WithTimeout(context.Background(), ShutdownGrace)
		if srv.Shutdown(grace) != nil {
			_ = srv.Close()
		}
		cancel()
	}
	<-healthDone
	if rec != nil {
		n, err := rec.Close()
		fmt.Fprintf(stderr, "ullm-router: recorded %d requests to %s\n", n, cfg.record)
		if err != nil {
			fmt.Fprintln(stderr, "ullm-router: the record is incomplete:", err)
			code = 1
		}
	}
	grace, cancel := context.WithTimeout(context.Background(), ShutdownGrace)
	defer cancel()
	if err := shutdownTracing(grace); err != nil {
		fmt.Fprintln(stderr, "ullm-router: the last spans were not sent:", err)
	}
	return code
}

func main() {
	os.Exit(run(os.Args[1:], os.Stderr))
}
