package telemetry

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"sync/atomic"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/metrics"
	"github.com/kabir-fx/uLLM/router/internal/routing"
)

const (
	frameInterval = time.Second / 15 // C2's flush rate
	decisionQueue = 1024
	retryAfter    = time.Second
	maxLine       = 4 << 20 // also the most a frame's data lines may hold together
)

// upstreamGap ends a replica's stream that sends nothing, not even its 10 s keepalive.
// Tests shorten it before Start.
var upstreamGap = 30 * time.Second

// Fan is the router's telemetry fan-in.
type Fan struct {
	decisions chan stamped
	metrics   *metrics.Router
	lost      atomic.Uint64
	keepalive time.Duration
	join      chan chan *reader
	leave     chan *reader
	done      chan struct{} // closed when the hub has ended every stream
}

type upstreamFrame struct {
	tag string
	f   frame
}

// Start runs one reader per pool replica and the hub goroutine that owns every cache,
// number and reader queue. It never fails: an unreachable replica is tried again each
// second. Everything stops when ctx ends, and open streams end with it.
func Start(ctx context.Context, pool *routing.Pool, client *http.Client, m *metrics.Router) *Fan {
	f := &Fan{
		decisions: make(chan stamped, decisionQueue),
		metrics:   m,
		keepalive: 10 * time.Second,
		join:      make(chan chan *reader),
		leave:     make(chan *reader),
		done:      make(chan struct{}),
	}
	h := newHub(pool, m, time.Now())
	h.lost = &f.lost
	frames := make(chan upstreamFrame)
	for _, r := range pool.Replicas() {
		go follow(ctx, client, r.Addr, upstreamGap, frames)
	}
	go f.run(ctx, h, frames)
	return f
}

func (f *Fan) run(ctx context.Context, h *hub, frames <-chan upstreamFrame) {
	tick := time.NewTicker(frameInterval)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			for r := range h.readers {
				close(r.q)
			}
			close(f.done)
			return
		case u := <-frames:
			h.upstream(u.tag, u.f)
		case d := <-f.decisions:
			h.decided(d)
		case reply := <-f.join:
			reply <- h.join()
		case r := <-f.leave:
			h.leave(r)
		case <-tick.C:
			h.tick()
		}
	}
}

// Decided records one pick. It never blocks: a full queue drops the decision and counts it.
// A nil *Fan does nothing.
func (f *Fan) Decided(d Decision) {
	if f == nil {
		return
	}
	select {
	case f.decisions <- stamped{d, time.Now()}:
	default:
		f.lost.Add(1)
		f.metrics.TelemetryDropped(1)
	}
}

// ServeHTTP serves GET /telemetry/stream: one C2 frame per SSE data line, and a keepalive
// comment after a quiet spell.
func (f *Fan) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	flusher, ok := w.(http.Flusher)
	if !ok {
		http.Error(w, "streaming unsupported", http.StatusInternalServerError)
		return
	}
	reply := make(chan *reader, 1)
	select {
	case f.join <- reply:
	case <-f.done:
		http.Error(w, "the router is stopping", http.StatusServiceUnavailable)
		return
	case <-r.Context().Done():
		return
	}
	rd := <-reply
	defer func() {
		select {
		case f.leave <- rd:
		case <-f.done:
		}
	}()
	w.Header().Set("Content-Type", "text/event-stream; charset=utf-8")
	w.Header().Set("Cache-Control", "no-cache")
	w.WriteHeader(http.StatusOK)
	flusher.Flush()
	quiet := time.NewTimer(f.keepalive)
	defer quiet.Stop()
	for {
		var err error
		select {
		case o, open := <-rd.q:
			if !open {
				return
			}
			_, err = fmt.Fprintf(w, "data: %s\n\n", o.data)
		case <-quiet.C:
			_, err = fmt.Fprint(w, ": keepalive\n\n")
		case <-r.Context().Done():
			return
		}
		if err != nil {
			return
		}
		flusher.Flush()
		quiet.Reset(f.keepalive)
	}
}

// follow reads one replica's stream for as long as ctx lasts, connecting again a second
// after each end.
func follow(ctx context.Context, client *http.Client, addr string, gapAfter time.Duration, frames chan<- upstreamFrame) {
	for {
		_ = read(ctx, client, addr, gapAfter, frames)
		select {
		case <-ctx.Done():
			return
		case <-time.After(retryAfter):
		}
	}
}

func read(ctx context.Context, client *http.Client, addr string, gapAfter time.Duration, frames chan<- upstreamFrame) error {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://"+addr+"/telemetry/stream", nil)
	if err != nil {
		return err
	}
	req.Header.Set("Accept", "text/event-stream")
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("%s: HTTP %d", addr, resp.StatusCode)
	}
	gap := time.AfterFunc(gapAfter, cancel)
	defer gap.Stop()
	lines := bufio.NewScanner(resp.Body)
	lines.Buffer(make([]byte, 64<<10), maxLine)
	var data []string
	size := 0
	for lines.Scan() {
		gap.Reset(gapAfter)
		line := lines.Text()
		if line != "" {
			if v, ok := strings.CutPrefix(line, "data:"); ok {
				v = strings.TrimPrefix(v, " ")
				if size += len(v); size > maxLine {
					return fmt.Errorf("%s: a frame over %d bytes", addr, maxLine)
				}
				data = append(data, v)
			}
			continue
		}
		if len(data) == 0 {
			continue
		}
		f, err := parse(strings.Join(data, "\n"))
		data, size = nil, 0
		if err != nil {
			return err
		}
		select {
		case frames <- upstreamFrame{addr, f}:
		case <-ctx.Done():
			return ctx.Err()
		}
	}
	return lines.Err()
}

// parse checks a C2 frame's envelope and that every event names its type.
func parse(data string) (frame, error) {
	var f frame
	if err := json.Unmarshal([]byte(data), &f); err != nil {
		return frame{}, err
	}
	if f.V != 1 {
		return frame{}, fmt.Errorf("telemetry version %d", f.V)
	}
	if f.Events == nil {
		return frame{}, errors.New("a frame without an events list")
	}
	for _, e := range f.Events {
		if eventType(e) == "" {
			return frame{}, errors.New("an event without a type")
		}
	}
	return f, nil
}
