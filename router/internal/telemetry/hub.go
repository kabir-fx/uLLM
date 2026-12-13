// Package telemetry merges every replica's C2 stream and the router's own events into one
// /telemetry/stream (R6, decision 0050).
package telemetry

import (
	"encoding/json"
	"slices"
	"sync/atomic"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/metrics"
	"github.com/kabir-fx/uLLM/router/internal/routing"
)

// RouterTag is Frame.replica on the router's own frames. No replica address can equal it.
const RouterTag = "router"

const readerQueue = 64

// kinds names each rule as C2's router.decision does.
var kinds = [routing.Rules]string{routing.ByLeastLoad: "least_load", routing.ByPrefix: "prefix", routing.ByRoundRobin: "round_robin"}

// Decision is one pick, as Decided records it.
type Decision struct {
	Rid     string // the router's id for the request, the same on every attempt
	Replica *routing.Replica
	Rule    routing.Rule
	Matched int  // messages matched by the prefix rule; 0 for least load
	Retry   bool // not the request's first attempt
}

type stamped struct {
	Decision
	at time.Time
}

// frame is C2's envelope. Events pass through undecoded.
type frame struct {
	V       int               `json:"v"`
	Replica string            `json:"replica"`
	Seq     uint64            `json:"seq"`
	T       float64           `json:"t"`
	Dropped uint64            `json:"dropped"`
	Events  []json.RawMessage `json:"events"`
}

// loss is what a dropped frame takes from a reader that a repair can give back.
type loss uint8

const (
	lostHello loss = 1 << iota
	lostSnapshot
	lostLimits
	lostReplicas
)

// kept are the event types a replica sends only on a change, so a reader that missed one
// needs it again: the newest of each since the replica's hello (decision 0053 adds limits).
var kept = map[string]loss{"kv.snapshot": lostSnapshot, "limits": lostLimits}

type out struct {
	tag    string
	events int
	loses  loss
	data   []byte
}

type reader struct {
	q     chan out
	seq   map[string]uint64
	stale map[string]loss
}

type cached struct {
	hello json.RawMessage
	after []json.RawMessage // the newest of each kept type since hello, in the order they came
	t     float64
}

type replicaEvent struct {
	Type     string  `json:"type"`
	T        float64 `json:"t"`
	Replica  string  `json:"replica"`
	Healthy  bool    `json:"healthy"`
	InFlight int64   `json:"in_flight"`
	Breaker  string  `json:"breaker"`
}

type decisionEvent struct {
	Type    string  `json:"type"`
	T       float64 `json:"t"`
	Rid     string  `json:"rid"`
	Replica string  `json:"replica"`
	Kind    string  `json:"kind"`
	Matched int     `json:"matched_messages"`
	Retry   bool    `json:"retry"`
}

var breakerNames = [...]string{routing.Closed: "closed", routing.HalfOpen: "half_open", routing.Open: "open"}

// hub owns every cache, number and reader queue. Only its goroutine calls its methods.
type hub struct {
	pool    *routing.Pool
	metrics *metrics.Router
	start   time.Time
	now     func() time.Time
	lost    *atomic.Uint64 // decisions Decided dropped since the last router frame
	cache   map[string]*cached
	shown   map[*routing.Replica]replicaEvent
	pending []json.RawMessage
	readers map[*reader]struct{}
}

func newHub(pool *routing.Pool, m *metrics.Router, start time.Time) *hub {
	return &hub{
		pool: pool, metrics: m, start: start, now: time.Now, lost: new(atomic.Uint64),
		cache: map[string]*cached{}, shown: map[*routing.Replica]replicaEvent{}, readers: map[*reader]struct{}{},
	}
}

func ms(d time.Duration) float64 { return float64(d.Microseconds()) / 1000 }

func eventType(e json.RawMessage) string {
	var head struct {
		Type string `json:"type"`
	}
	_ = json.Unmarshal(e, &head)
	return head.Type
}

func (h *hub) join() *reader {
	r := &reader{q: make(chan out, readerQueue), seq: map[string]uint64{}, stale: map[string]loss{}}
	h.readers[r] = struct{}{}
	for _, rep := range h.pool.Replicas() {
		if c := h.cache[rep.Addr]; c != nil && c.hello != nil {
			h.send(r, rep.Addr, c.t, 0, c.state(lostHello))
		}
	}
	if len(h.shown) > 0 {
		h.send(r, RouterTag, ms(h.now().Sub(h.start)), 0, h.replicas())
	}
	return r
}

func (h *hub) leave(r *reader) { delete(h.readers, r) }

// state is what repairs the loss: the hello and every kept event after it, or the kept
// events lost.
func (c *cached) state(l loss) []json.RawMessage {
	var events []json.RawMessage
	if l&lostHello != 0 && c.hello != nil {
		events = append(events, c.hello)
	}
	for _, e := range c.after {
		if l&(lostHello|kept[eventType(e)]) != 0 {
			events = append(events, e)
		}
	}
	return events
}

func (c *cached) keep(e json.RawMessage) {
	typ := eventType(e)
	c.after = slices.DeleteFunc(c.after, func(old json.RawMessage) bool { return eventType(old) == typ })
	c.after = append(c.after, e)
}

func (h *hub) upstream(tag string, f frame) {
	c := h.cache[tag]
	if c == nil {
		c = &cached{}
		h.cache[tag] = c
	}
	c.t = f.T
	for _, e := range f.Events {
		typ := eventType(e)
		if typ == "hello" {
			c.hello, c.after = e, nil
		} else if kept[typ] != 0 {
			c.keep(e)
		}
	}
	for r := range h.readers {
		h.send(r, tag, f.T, f.Dropped, f.Events)
	}
}

func (h *hub) decided(d stamped) {
	e, _ := json.Marshal(decisionEvent{"router.decision", ms(d.at.Sub(h.start)), d.Rid, d.Replica.Addr, kinds[d.Rule], d.Matched, d.Retry})
	h.pending = append(h.pending, e)
}

// tick sends the router's frame, then repairs what each reader lost.
func (h *hub) tick() {
	t := ms(h.now().Sub(h.start))
	for _, rep := range h.pool.Replicas() {
		now := replicaEvent{"router.replica", t, rep.Addr, rep.Healthy(), max(0, rep.InFlight()), breakerNames[rep.Breaker()]}
		was, ok := h.shown[rep]
		was.T = t
		if !ok || was != now {
			h.shown[rep] = now
			e, _ := json.Marshal(now)
			h.pending = append(h.pending, e)
		}
	}
	if lost := h.lost.Swap(0); len(h.pending) > 0 || lost > 0 {
		for r := range h.readers {
			h.send(r, RouterTag, t, lost, h.pending)
		}
		h.pending = nil
	}
	for r := range h.readers {
		stale := r.stale
		r.stale = map[string]loss{}
		for tag, l := range stale {
			if tag == RouterTag {
				h.send(r, tag, t, 0, h.replicas())
			} else if c := h.cache[tag]; c != nil {
				if events := c.state(l); len(events) > 0 {
					h.send(r, tag, c.t, 0, events)
				}
			}
		}
	}
}

func (h *hub) replicas() []json.RawMessage {
	var events []json.RawMessage
	for _, rep := range h.pool.Replicas() {
		if e, ok := h.shown[rep]; ok {
			b, _ := json.Marshal(e)
			events = append(events, b)
		}
	}
	return events
}

// send queues one frame for r. A full queue loses its oldest frame, a gap in that tag's seq.
func (h *hub) send(r *reader, tag string, t float64, dropped uint64, events []json.RawMessage) {
	data, _ := json.Marshal(frame{V: 1, Replica: tag, Seq: r.seq[tag], T: t, Dropped: dropped, Events: events})
	r.seq[tag]++
	o := out{tag: tag, events: len(events), data: data}
	for _, e := range events {
		switch typ := eventType(e); typ {
		case "hello":
			o.loses |= lostHello
		case "router.replica":
			o.loses |= lostReplicas
		default:
			o.loses |= kept[typ]
		}
	}
	select {
	case r.q <- o:
		return
	default:
	}
	select {
	case old := <-r.q:
		h.metrics.TelemetryDropped(uint64(old.events))
		if old.loses != 0 {
			r.stale[old.tag] |= old.loses
		}
	default:
	}
	r.q <- o
}
