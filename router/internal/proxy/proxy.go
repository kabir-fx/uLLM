// Package proxy forwards OpenAI requests to a replica and streams the reply back (R1,
// decision 0045). A request is retried on another replica only while the client has
// seen nothing: after a 503, or a failure before the reply's headers other than their timeout.
package proxy

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"hash/maphash"
	"io"
	"net"
	"net/http"
	"strings"
	"sync/atomic"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/metrics"
	"github.com/kabir-fx/uLLM/router/internal/routing"
	"github.com/kabir-fx/uLLM/router/internal/telemetry"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/trace"
)

// MaxBody bounds the request body the router holds for a retry. The engine's own cap for
// Qwen3-0.6B is 5,963,776 bytes (decision 0045), so the engine's stays the one that decides.
const MaxBody = 8 << 20

// ReplicaHeader names the replica that served a reply.
const ReplicaHeader = "X-Ullm-Replica"

type Timeouts struct {
	Connect   time.Duration
	FirstByte time.Duration // until the reply's headers
	Gap       time.Duration // between two reads of the reply's body
}

// DefaultTimeouts are R1's starting values. No total timeout: a long answer is not a failure.
var DefaultTimeouts = Timeouts{Connect: time.Second, FirstByte: 30 * time.Second, Gap: 30 * time.Second}

// Hop-by-hop headers (RFC 9110, 7.6.1) belong to one connection and are not forwarded.
var hopByHop = []string{
	"Connection", "Keep-Alive", "Proxy-Authenticate", "Proxy-Authorization",
	"Proxy-Connection", "Te", "Trailer", "Transfer-Encoding", "Upgrade",
}

// Recorder receives each pick: the telemetry fan-in, or a test's record.
type Recorder interface {
	Decided(telemetry.Decision)
}

// traceContext reads and writes W3C traceparent, built here so no global or environment
// setting changes it (decision 0052).
var traceContext = propagation.TraceContext{}

type handler struct {
	tracer    trace.Tracer
	pool      *routing.Pool
	metrics   *metrics.Router
	decisions Recorder
	requests  atomic.Uint64
	client    *http.Client
	gap       time.Duration
	seed      maphash.Seed
	record    func(arrival time.Time, body []byte)
}

// New makes the proxy. Each request is a router.request span and each attempt a
// router.forward span under it, whose context the replica gets as its traceparent. With a
// no-op tracer, a valid client traceparent and its tracestate reach the replica in canonical
// form; an invalid traceparent reaches it as sent, without its tracestate (decision 0052).
// record, when not nil, gets each chat request's body before routing (R7, decision 0051).
func New(pool *routing.Pool, m *metrics.Router, t Timeouts, decisions Recorder, tracer trace.Tracer, record func(arrival time.Time, body []byte)) http.Handler {
	transport := &http.Transport{
		DialContext:           (&net.Dialer{Timeout: t.Connect}).DialContext,
		ResponseHeaderTimeout: t.FirstByte,
		DisableCompression:    true,
		MaxIdleConnsPerHost:   64, // the engine's default max_in_flight; Go's default of 2 redials under load
	}
	return &handler{tracer: tracer, pool: pool, metrics: m, decisions: decisions, client: &http.Client{Transport: transport}, gap: t.Gap, seed: maphash.MakeSeed(), record: record}
}

func (h *handler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	arrival := time.Now()
	ctx, span := h.tracer.Start(traceContext.Extract(r.Context(), propagation.HeaderCarrier(r.Header)),
		"router.request", trace.WithSpanKind(trace.SpanKindServer), trace.WithAttributes(attribute.String("path", r.URL.Path)))
	defer span.End()
	r = r.WithContext(ctx)
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, MaxBody))
	var tooLarge *http.MaxBytesError
	switch {
	case errors.As(err, &tooLarge):
		writeError(w, 400, "invalid_request_error", "invalid_value",
			fmt.Sprintf("the request body is over %d bytes", MaxBody))
		return
	case err != nil:
		writeError(w, 400, "invalid_request_error", "invalid_value", "the request body could not be read")
		return
	}
	var prefix []uint64
	if r.URL.Path == "/v1/chat/completions" {
		if h.record != nil {
			h.record(arrival, body)
		}
		prefix = prefixKeys(h.seed, body)
	}
	rid := fmt.Sprintf("q%d", h.requests.Add(1)-1)
	span.SetAttributes(attribute.String("rid", rid))
	var tried []*routing.Replica
	var busy *http.Response // the last 503, sent to the client when no replica is left
	var busyFrom *routing.Replica
	for {
		lease, ok := h.pool.Pick(tried, prefix)
		if !ok {
			if busy != nil {
				_ = h.stream(w, r, busyFrom, busy, func() {})
				return
			}
			h.metrics.NoReplica()
			span.SetStatus(codes.Error, "no_replica")
			w.Header().Set("Retry-After", "1")
			writeError(w, 503, "server_error", "no_replica", "no healthy replica could take the request")
			return
		}
		if lease.ByPrefix {
			h.metrics.Decided(metrics.Prefix)
		} else {
			h.metrics.Decided(metrics.LeastLoad)
		}
		if len(tried) > 0 {
			h.metrics.Retried()
		}
		h.decisions.Decided(telemetry.Decision{
			Rid: rid, Replica: lease.Replica, ByPrefix: lease.ByPrefix, Matched: lease.Matched, Retry: len(tried) > 0,
		})
		retried := len(tried) > 0
		tried = append(tried, lease.Replica)
		if resp, retry := h.attempt(w, r, lease, body, retried); !retry {
			return
		} else if resp != nil {
			busy, busyFrom = resp, lease.Replica
		}
	}
}

// attempt sends the request to the lease's replica and, unless it may go to another one,
// answers the client. A 503 to retry comes back read whole, so it can still be sent if no
// replica is left. The lease ends with what the attempt says of the replica (decision 0046).
func (h *handler) attempt(w http.ResponseWriter, r *http.Request, lease routing.Lease, body []byte, retried bool) (busy *http.Response, retry bool) {
	rep := lease.Replica
	traced, span := h.tracer.Start(r.Context(), "router.forward", trace.WithSpanKind(trace.SpanKindClient),
		trace.WithAttributes(attribute.String("replica", rep.Addr), attribute.Bool("retry", retried)))
	status := 0 // the replica's HTTP status; 0 when it sent none
	outcome := routing.NoVerdict
	defer func() {
		if r.URL.Path != "/v1/chat/completions" { // the engine answers the rest without its engine thread
			outcome = routing.NoVerdict
		}
		lease.Done(outcome)
	}()
	defer func() { // before the verdict above is cleared: the span says what the attempt did
		span.SetAttributes(attribute.Int("status", status))
		if outcome == routing.Failed {
			span.SetStatus(codes.Error, "replica_failed")
		}
		span.End()
	}()
	ctx, cancel := context.WithCancel(traced)
	defer cancel()
	resp, err := h.send(ctx, rep, r, body)
	if err == nil {
		status = resp.StatusCode
	}
	switch {
	case err != nil && r.Context().Err() != nil: // the client left
		return nil, false
	case err != nil && isHeaderTimeout(err):
		// Alive but slow: another replica would likely be as slow, and each try costs FirstByte.
		outcome = routing.Failed
		h.metrics.UpstreamError(rep)
		writeError(w, 502, "server_error", "upstream_error", "the replica sent no reply in time")
		return nil, false
	case err != nil:
		// Nothing reached the client, and a replica whose connection fails aborts the
		// request (decision 0011), so sending it again does not run it twice.
		outcome = routing.Failed
		h.metrics.UpstreamError(rep)
		return nil, true
	case resp.StatusCode == http.StatusServiceUnavailable:
		gap := time.AfterFunc(h.gap, cancel)
		body, err := drain(resp)
		gap.Stop()
		switch {
		case err != nil && r.Context().Err() != nil:
			return nil, false
		case err != nil:
			outcome = routing.Failed
			h.metrics.UpstreamError(rep)
			return nil, true
		case errorCode(body) != "queue_full": // a full replica is working; any other 503 is the engine failing (C1)
			outcome = routing.Failed
		}
		return resp, true
	default:
		outcome = h.stream(w, r, rep, resp, cancel)
		return nil, false
	}
}

func (h *handler) send(ctx context.Context, rep *routing.Replica, in *http.Request, body []byte) (*http.Response, error) {
	out, err := http.NewRequestWithContext(ctx, in.Method, "http://"+rep.Addr+in.URL.RequestURI(), bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	out.Header = in.Header.Clone()
	for _, name := range hopByHop {
		out.Header.Del(name)
	}
	// W3C drops a tracestate whose traceparent is invalid; Inject writes it back for a valid one.
	out.Header.Del("tracestate")
	traceContext.Inject(ctx, propagation.HeaderCarrier(out.Header))
	return h.client.Do(out)
}

// stream commits the reply, after which no retry is possible, and copies it, flushing each
// read. A read that fails, or that waits longer than the gap, ends an SSE reply with an
// error event, as the engine ends a failed one. A reply of 500 or more, or an SSE reply
// that ends without [DONE] (C1), is the replica's failure; only one under 400 is its success.
func (h *handler) stream(w http.ResponseWriter, r *http.Request, rep *routing.Replica, resp *http.Response, cancel context.CancelFunc) routing.Outcome {
	defer resp.Body.Close()
	for name, values := range resp.Header {
		w.Header()[name] = values
	}
	for _, name := range hopByHop {
		w.Header().Del(name)
	}
	w.Header().Set(ReplicaHeader, rep.Addr)
	w.WriteHeader(resp.StatusCode)
	h.metrics.Committed(rep)
	flusher, _ := w.(http.Flusher)

	gap := time.AfterFunc(h.gap, cancel)
	defer gap.Stop()
	sse := strings.HasPrefix(resp.Header.Get("Content-Type"), "text/event-stream")
	buf := make([]byte, 32<<10)
	tail := "\n\n" // the last bytes sent: an event boundary until the replica sends any
	for {
		n, err := resp.Body.Read(buf)
		gap.Stop() // the gap times the replica, not a slow client
		if n > 0 {
			if _, werr := w.Write(buf[:n]); werr != nil {
				return routing.NoVerdict // the client left; its context cancels the upstream request
			}
			tail += string(buf[max(0, n-len(sseDone)):n])
			tail = tail[max(0, len(tail)-len(sseDone)):]
			if flusher != nil {
				flusher.Flush()
			}
		}
		if err == io.EOF {
			switch {
			case resp.StatusCode >= 500 || sse && !strings.HasSuffix(tail, sseDone):
				return routing.Failed
			case resp.StatusCode >= 400: // the engine refuses a bad request before its engine thread sees it
				return routing.NoVerdict
			}
			return routing.Succeeded
		}
		if err != nil {
			if r.Context().Err() != nil {
				return routing.NoVerdict
			}
			h.metrics.UpstreamError(rep)
			if sse {
				if !strings.HasSuffix(tail, "\n\n") {
					fmt.Fprint(w, "\n\n") // ends the half-written event, so the error event stands alone
				}
				fmt.Fprintf(w, "data: %s\n\n", errorBody("server_error", "upstream_error", "the replica failed mid-reply"))
				if flusher != nil {
					flusher.Flush()
				}
			}
			return routing.Failed
		}
		gap.Reset(h.gap)
	}
}

// sseDone ends every complete SSE reply (C1).
const sseDone = "data: [DONE]\n\n"

// drain reads a small reply whole, so its connection can be reused and the reply sent later.
func drain(resp *http.Response) ([]byte, error) {
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, 64<<10))
	resp.Body = io.NopCloser(bytes.NewReader(body))
	return body, err
}

// errorCode is the code of a C1 error body, or "" for any other body.
func errorCode(body []byte) string {
	var e struct {
		Error struct {
			Code string `json:"code"`
		} `json:"error"`
	}
	_ = json.Unmarshal(body, &e)
	return e.Error.Code
}

func isHeaderTimeout(err error) bool {
	var ne net.Error
	return errors.As(err, &ne) && ne.Timeout() && !isDial(err)
}

func isDial(err error) bool {
	var op *net.OpError
	return errors.As(err, &op) && op.Op == "dial"
}

func errorBody(kind, code, message string) []byte {
	b, _ := json.Marshal(map[string]any{
		"error": map[string]any{"message": message, "type": kind, "param": nil, "code": code},
	})
	return b
}

func writeError(w http.ResponseWriter, status int, kind, code, message string) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_, _ = w.Write(errorBody(kind, code, message))
}
