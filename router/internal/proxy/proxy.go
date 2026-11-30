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
	"io"
	"net"
	"net/http"
	"strings"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/metrics"
	"github.com/kabir-fx/uLLM/router/internal/routing"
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

type handler struct {
	pool    *routing.Pool
	metrics *metrics.Router
	client  *http.Client
	gap     time.Duration
}

func New(pool *routing.Pool, m *metrics.Router, t Timeouts) http.Handler {
	transport := &http.Transport{
		DialContext:           (&net.Dialer{Timeout: t.Connect}).DialContext,
		ResponseHeaderTimeout: t.FirstByte,
		DisableCompression:    true,
		MaxIdleConnsPerHost:   64, // the engine's default max_in_flight; Go's default of 2 redials under load
	}
	return &handler{pool: pool, metrics: m, client: &http.Client{Transport: transport}, gap: t.Gap}
}

func (h *handler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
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
	var tried []*routing.Replica
	var busy *http.Response // the last 503, sent to the client when no replica is left
	var busyFrom *routing.Replica
	for {
		lease, ok := h.pool.Pick(tried)
		if !ok {
			if busy != nil {
				h.stream(w, r, busyFrom, busy, func() {})
				return
			}
			h.metrics.NoReplica()
			w.Header().Set("Retry-After", "1")
			writeError(w, 503, "server_error", "no_replica", "no healthy replica could take the request")
			return
		}
		h.metrics.Decided(metrics.LeastLoad)
		if len(tried) > 0 {
			h.metrics.Retried()
		}
		tried = append(tried, lease.Replica)
		if resp, retry := h.attempt(w, r, lease, body); !retry {
			return
		} else if resp != nil {
			busy, busyFrom = resp, lease.Replica
		}
	}
}

// attempt sends the request to rep and, unless it may go to another replica, answers the
// client. A 503 to retry comes back read whole, so it can still be sent if no replica is left.
func (h *handler) attempt(w http.ResponseWriter, r *http.Request, lease routing.Lease, body []byte) (busy *http.Response, retry bool) {
	defer lease.Done(routing.NoVerdict)
	rep := lease.Replica
	ctx, cancel := context.WithCancel(r.Context())
	defer cancel()
	resp, err := h.send(ctx, rep, r, body)
	switch {
	case err != nil && r.Context().Err() != nil: // the client left
		return nil, false
	case err != nil && isHeaderTimeout(err):
		// Alive but slow: another replica would likely be as slow, and each try costs FirstByte.
		h.metrics.UpstreamError(rep)
		writeError(w, 502, "server_error", "upstream_error", "the replica sent no reply in time")
		return nil, false
	case err != nil:
		// Nothing reached the client, and a replica whose connection fails aborts the
		// request (decision 0011), so sending it again does not run it twice.
		h.metrics.UpstreamError(rep)
		return nil, true
	case resp.StatusCode == http.StatusServiceUnavailable:
		return drained(resp), true
	default:
		h.stream(w, r, rep, resp, cancel)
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
	return h.client.Do(out)
}

// stream commits the reply, after which no retry is possible, and copies it, flushing each
// read. A read that fails, or that waits longer than the gap, ends an SSE reply with an
// error event, as the engine ends a failed one.
func (h *handler) stream(w http.ResponseWriter, r *http.Request, rep *routing.Replica, resp *http.Response, cancel context.CancelFunc) {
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
	buf := make([]byte, 32<<10)
	tail := "\n\n" // the last two bytes sent: an event boundary until the replica sends any
	for {
		n, err := resp.Body.Read(buf)
		gap.Stop() // the gap times the replica, not a slow client
		if n > 0 {
			if _, werr := w.Write(buf[:n]); werr != nil {
				return // the client left; its context cancels the upstream request
			}
			tail += string(buf[max(0, n-2):n])
			tail = tail[len(tail)-2:]
			if flusher != nil {
				flusher.Flush()
			}
		}
		if err == io.EOF {
			return
		}
		if err != nil {
			if r.Context().Err() != nil {
				return
			}
			h.metrics.UpstreamError(rep)
			if strings.HasPrefix(resp.Header.Get("Content-Type"), "text/event-stream") {
				if tail != "\n\n" {
					fmt.Fprint(w, "\n\n") // ends the half-written event, so the error event stands alone
				}
				fmt.Fprintf(w, "data: %s\n\n", errorBody("server_error", "upstream_error", "the replica failed mid-reply"))
				if flusher != nil {
					flusher.Flush()
				}
			}
			return
		}
		gap.Reset(h.gap)
	}
}

// drained reads a small reply whole, so its connection can be reused and the reply sent later.
func drained(resp *http.Response) *http.Response {
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 64<<10))
	resp.Body = io.NopCloser(bytes.NewReader(body))
	return resp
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
