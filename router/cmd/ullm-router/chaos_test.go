//go:build chaos

// The chaos test (6.7, decision 0045): three `ullm serve --fake` replicas behind the router,
// one killed with SIGKILL in the middle of a run, then started again. `make chaos` runs it.
package main

import (
	"bufio"
	"context"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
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

const (
	interval = 200 * time.Millisecond
	clients  = 12
	// At the fake runner's latency a reply of this many tokens streams for seconds, so the
	// kill finds replies in the middle of their stream.
	replyTokens = 2000
)

type engine struct {
	t    *testing.T
	addr string
	cmd  *exec.Cmd
	log  *os.File
}

// startEngine runs `ullm serve --fake` with flags in its own process group, so a kill
// reaches the server and not only `uv`, and waits until it answers /health.
func startEngine(t *testing.T, addr string, flags ...string) *engine {
	t.Helper()
	root, err := filepath.Abs("../../..")
	if err != nil {
		t.Fatal(err)
	}
	_, port, _ := net.SplitHostPort(addr)
	log, err := os.CreateTemp(t.TempDir(), "engine-"+port+"-*.log")
	if err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command("uv", append([]string{"run", "--locked", "ullm", "serve", "--fake", "--port", port, "--telemetry", "off"}, flags...)...)
	cmd.Dir = root
	cmd.Stdout, cmd.Stderr = log, log
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	e := &engine{t: t, addr: addr, cmd: cmd, log: log}
	t.Cleanup(e.kill)
	deadline := time.Now().Add(90 * time.Second)
	for !healthy(addr) {
		if time.Now().After(deadline) {
			e.kill()
			out, _ := os.ReadFile(log.Name())
			t.Fatalf("replica %s did not start:\n%s", addr, out)
		}
		time.Sleep(50 * time.Millisecond)
	}
	return e
}

// stop interrupts the server once and waits for it to exit. The signal goes to uv alone,
// which forwards it: sent to the group as well, the server gets two and may exit 130.
func (e *engine) stop() {
	_ = e.cmd.Process.Signal(syscall.SIGINT)
	exited := make(chan error, 1)
	go func() { exited <- e.cmd.Wait() }()
	select {
	case err := <-exited:
		if err != nil {
			out, _ := os.ReadFile(e.log.Name())
			e.t.Fatalf("replica %s exited with %v:\n%s", e.addr, err, out)
		}
	case <-time.After(20 * time.Second):
		e.kill()
		e.t.Fatalf("replica %s did not stop on SIGINT", e.addr)
	}
}

func (e *engine) kill() {
	if e.cmd.Process == nil || e.cmd.ProcessState != nil {
		return
	}
	_ = syscall.Kill(-e.cmd.Process.Pid, syscall.SIGKILL)
	_ = e.cmd.Wait()
}

func healthy(addr string) bool {
	c := http.Client{Timeout: time.Second}
	resp, err := c.Get("http://" + addr + "/health")
	if err != nil {
		return false
	}
	resp.Body.Close()
	return resp.StatusCode == 200
}

func freeAddr(t *testing.T) string {
	t.Helper()
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	return l.Addr().String()
}

type outcome int

const (
	done       outcome = iota + 1 // ended with [DONE]
	errorEvent                    // ended with the router's error event and no [DONE]
	other
)

type reply struct {
	replica    string
	status     int
	start, end time.Time
	outcome    outcome
	text       string // the last lines, for a failure message
}

// open counts, by replica, the replies whose headers came and whose stream has not ended.
type open struct {
	mu sync.Mutex
	n  map[string]int
}

func (o *open) add(replica string, d int) {
	o.mu.Lock()
	defer o.mu.Unlock()
	o.n[replica] += d
}

func (o *open) of(replica string) int {
	o.mu.Lock()
	defer o.mu.Unlock()
	return o.n[replica]
}

// asked numbers the prompts. Each request has its own, so prefix routing (decision 0048)
// holds none of them to one replica and least load spreads them, as the checks assume.
var asked atomic.Int64

func ask(url string, streams *open) reply {
	r := reply{start: time.Now()}
	body := fmt.Sprintf(`{"model":"fake","stream":true,"max_tokens":%d,"messages":[{"role":"user","content":"hi %d"}]}`,
		replyTokens, asked.Add(1))
	resp, err := http.Post(url+"/v1/chat/completions", "application/json", strings.NewReader(body))
	if err != nil {
		r.end, r.outcome, r.text = time.Now(), other, err.Error()
		return r
	}
	defer resp.Body.Close()
	r.replica, r.status = resp.Header.Get(proxy.ReplicaHeader), resp.StatusCode
	streams.add(r.replica, 1)
	defer streams.add(r.replica, -1)
	lines := bufio.NewScanner(resp.Body)
	lines.Buffer(make([]byte, 64<<10), 1<<20)
	var last string
	for lines.Scan() {
		if line := lines.Text(); line != "" {
			last = line
		}
	}
	r.end, r.text = time.Now(), last
	switch {
	case last == "data: [DONE]":
		r.outcome = done
	case strings.HasPrefix(last, `data: {"error"`) && strings.Contains(last, `"code":"upstream_error"`):
		r.outcome = errorEvent
	default:
		r.outcome = other
	}
	return r
}

func series(t *testing.T, m *metrics.Router, name string) int {
	t.Helper()
	var out strings.Builder
	m.Render(&out)
	found := regexp.MustCompile(`(?m)^` + regexp.QuoteMeta(name) + ` (\d+)$`).FindStringSubmatch(out.String())
	if found == nil {
		t.Fatalf("no series %s", name)
	}
	v, _ := strconv.Atoi(found[1])
	return v
}

func waitFor(t *testing.T, within time.Duration, what string, cond func() bool) time.Duration {
	t.Helper()
	start := time.Now()
	for !cond() {
		if time.Since(start) > within {
			t.Fatalf("%s: not within %v", what, within)
		}
		time.Sleep(5 * time.Millisecond)
	}
	return time.Since(start)
}

func TestChaosAReplicaKilledMidRun(t *testing.T) {
	addrs := []string{freeAddr(t), freeAddr(t), freeAddr(t)}
	engines := make([]*engine, len(addrs))
	var wg sync.WaitGroup
	for i, a := range addrs {
		wg.Go(func() { engines[i] = startEngine(t, a) })
	}
	wg.Wait()
	if t.Failed() {
		t.FailNow()
	}

	// The kill can open the victim's breaker. A cooldown of one check keeps the test from
	// depending on how long the restart takes.
	pool := routing.NewPool(addrs, routing.Breaker{Failures: routing.DefaultBreaker.Failures, Cooldown: interval}, routing.PrefixAware)
	m := metrics.New(pool)
	ctx, stopHealth := context.WithCancel(context.Background())
	healthDone := make(chan struct{})
	go func() { health.Run(ctx, pool, interval, &http.Client{}); close(healthDone) }()
	defer func() { stopHealth(); <-healthDone }()
	router := httptest.NewServer(newHandler(pool, m, proxy.DefaultTimeouts, noop.NewTracerProvider().Tracer(""), telemetry.Start(ctx, pool, &http.Client{}, m), nil))
	defer router.Close()
	waitFor(t, 2*interval, "every replica healthy", func() bool {
		for _, r := range pool.Replicas() {
			if !r.Healthy() {
				return false
			}
		}
		return true
	})

	streams := &open{n: map[string]int{}}
	var mu sync.Mutex
	var replies []reply
	record := func(r reply) { mu.Lock(); replies = append(replies, r); mu.Unlock() }
	stop := make(chan struct{})
	var load sync.WaitGroup
	for range clients {
		load.Go(func() {
			for {
				select {
				case <-stop:
					return
				default:
					record(ask(router.URL, streams))
				}
			}
		})
	}

	// Concurrent picks can give one replica five of the twelve streams (Pick's counts are an
	// estimate), and cutting five opens a breaker before the burst can reach it. The victim is
	// the replica with the fewest streams, at most four.
	vi := -1
	waitFor(t, 30*time.Second, "every client streaming, several on each replica", func() bool {
		total, fewest := 0, 0
		vi = -1
		for i, r := range pool.Replicas() {
			n := streams.of(r.Addr)
			total += n
			if vi < 0 || n < fewest {
				vi, fewest = i, n
			}
		}
		return total == clients && fewest >= 3
	})
	victim := pool.Replicas()[vi]
	retriesBefore := series(t, m, "ullm_router_retries_total")
	killed := time.Now()
	engines[vi].kill()

	// Fresh requests while the router still holds the victim healthy: its cut replies left it
	// the least loaded, so those its breaker admits go to it, and each must be retried elsewhere.
	var burst sync.WaitGroup
	for range 2 * len(addrs) {
		burst.Go(func() { record(ask(router.URL, streams)) })
	}
	tookDown := waitFor(t, (health.Misses+1)*interval, "the victim marked down", func() bool { return !victim.Healthy() })
	down := time.Now()
	burst.Wait()
	time.Sleep(2 * time.Second) // more replies after the victim is down
	close(stop)
	load.Wait()

	t.Logf("%d replies; the victim went down %v after the kill", len(replies), tookDown)
	cut := 0
	for _, r := range replies {
		label := fmt.Sprintf("reply from %q (status %d) %v to %v after the kill: %q",
			r.replica, r.status, r.start.Sub(killed), r.end.Sub(killed), r.text)
		switch {
		case r.status != 200 || r.replica == "":
			t.Errorf("not committed: %s", label)
		case r.replica == victim.Addr && r.end.After(killed) && r.start.Before(killed):
			// One that read [DONE] just before the kill and saw EOF just after it ended whole.
			switch r.outcome {
			case errorEvent:
				cut++
			case done:
			default:
				t.Errorf("streaming on the victim at the kill, so it must end with the error event: %s", label)
			}
		case r.replica == victim.Addr && r.start.After(down):
			t.Errorf("sent to the victim after it was marked down: %s", label)
		case r.outcome != done:
			t.Errorf("must end with [DONE]: %s", label)
		}
	}
	if cut == 0 {
		t.Error("the kill cut no reply, so the test proves nothing about mid-stream failure")
	}
	if retries := series(t, m, "ullm_router_retries_total") - retriesBefore; retries == 0 {
		t.Error("no request was retried after the kill")
	}
	if n := series(t, m, fmt.Sprintf(`ullm_router_upstream_errors_total{replica=%q}`, victim.Addr)); n < cut {
		t.Errorf("upstream errors on the victim %d, fewer than the %d replies cut", n, cut)
	}
	// O2: the router's counts equal what the clients saw.
	committed := 0
	for _, r := range pool.Replicas() {
		committed += series(t, m, fmt.Sprintf(`ullm_router_requests_total{replica=%q}`, r.Addr))
	}
	if committed != len(replies) {
		t.Errorf("requests_total sums to %d, the clients got %d replies", committed, len(replies))
	}
	t.Logf("%d replies cut, %d retries", cut, series(t, m, "ullm_router_retries_total")-retriesBefore)

	// Started again on its port, the victim is back within two checks and serves again.
	engines[vi] = startEngine(t, victim.Addr)
	waitFor(t, 2*interval, "the victim healthy again", victim.Healthy)
	served := map[string]int{}
	for range len(addrs) {
		r := ask(router.URL, streams)
		if r.outcome != done {
			t.Fatalf("after the restart: %q from %q", r.text, r.replica)
		}
		served[r.replica]++
	}
	if served[victim.Addr] != 1 {
		t.Errorf("after the restart, replies by replica %v: want one from the victim", served)
	}
}
