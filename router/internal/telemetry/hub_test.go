package telemetry

import (
	"encoding/json"
	"fmt"
	"slices"
	"testing"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/metrics"
	"github.com/kabir-fx/uLLM/router/internal/routing"
)

type wire struct {
	V       int               `json:"v"`
	Replica string            `json:"replica"`
	Seq     uint64            `json:"seq"`
	T       float64           `json:"t"`
	Dropped uint64            `json:"dropped"`
	Events  []json.RawMessage `json:"events"`
}

func newTestHub(t *testing.T, addrs ...string) (*hub, *routing.Pool, *metrics.Router) {
	t.Helper()
	pool := routing.NewPool(addrs, routing.DefaultBreaker, routing.PrefixAware)
	m := metrics.New(pool)
	return newHub(pool, m, time.Now()), pool, m
}

func ev(typ string, fields ...string) json.RawMessage {
	s := fmt.Sprintf(`{"type":%q`, typ)
	for i := 0; i+1 < len(fields); i += 2 {
		s += fmt.Sprintf(`,%q:%s`, fields[i], fields[i+1])
	}
	return json.RawMessage(s + "}")
}

func upFrame(seq uint64, events ...json.RawMessage) frame {
	return frame{V: 1, Replica: "r1", Seq: seq, T: float64(seq), Events: events}
}

// queued empties r's queue without blocking.
func queued(t *testing.T, r *reader) []wire {
	t.Helper()
	var out []wire
	for {
		select {
		case o := <-r.q:
			var w wire
			if err := json.Unmarshal(o.data, &w); err != nil {
				t.Fatalf("queued frame %s: %v", o.data, err)
			}
			out = append(out, w)
		default:
			return out
		}
	}
}

func types(w wire) []string {
	var out []string
	for _, e := range w.Events {
		var head struct {
			Type string `json:"type"`
		}
		_ = json.Unmarshal(e, &head)
		out = append(out, head.Type)
	}
	return out
}

func TestFramesAreTaggedAndNumberedPerReplica(t *testing.T) {
	h, _, _ := newTestHub(t, "127.0.0.1:8001", "127.0.0.1:8002")
	r := h.join()
	h.upstream("127.0.0.1:8001", upFrame(7, ev("step")))
	h.upstream("127.0.0.1:8002", upFrame(3, ev("step")))
	h.upstream("127.0.0.1:8001", upFrame(8, ev("req.arrived", "rid", `"r1-0"`)))
	got := queued(t, r)
	want := []struct {
		tag string
		seq uint64
	}{{"127.0.0.1:8001", 0}, {"127.0.0.1:8002", 0}, {"127.0.0.1:8001", 1}}
	if len(got) != len(want) {
		t.Fatalf("got %d frames, want %d", len(got), len(want))
	}
	for i, w := range want {
		if got[i].V != 1 || got[i].Replica != w.tag || got[i].Seq != w.seq {
			t.Fatalf("frame %d is %+v, want v 1, replica %s, seq %d", i, got[i], w.tag, w.seq)
		}
	}
	if string(got[2].Events[0]) != `{"type":"req.arrived","rid":"r1-0"}` {
		t.Fatalf("event changed on the way: %s", got[2].Events[0])
	}
	if got[0].T != 7 {
		t.Fatalf("t %v, want the replica's own 7", got[0].T)
	}
}

func TestANewReaderGetsEachReplicasNewestHelloAndSnapshotFirst(t *testing.T) {
	h, _, _ := newTestHub(t, "a:1", "b:2")
	h.upstream("a:1", upFrame(0, ev("hello", "n", "1"), ev("step")))
	h.upstream("a:1", upFrame(1, ev("kv.snapshot", "n", "1")))
	h.upstream("a:1", upFrame(2, ev("kv.snapshot", "n", "2")))
	h.upstream("b:2", upFrame(0, ev("hello", "n", "1"), ev("kv.snapshot", "n", "1")))
	h.upstream("b:2", upFrame(1, ev("hello", "n", "2"))) // b restarted: its old snapshot is gone
	got := queued(t, h.join())
	if len(got) != 2 {
		t.Fatalf("got %d frames, want one per replica", len(got))
	}
	if got[0].Replica != "a:1" || string(got[0].Events[0]) != `{"type":"hello","n":1}` || string(got[0].Events[1]) != `{"type":"kv.snapshot","n":2}` || len(got[0].Events) != 2 {
		t.Fatalf("a's first frame %+v", got[0])
	}
	if got[1].Replica != "b:2" || len(got[1].Events) != 1 || string(got[1].Events[0]) != `{"type":"hello","n":2}` {
		t.Fatalf("b's first frame %+v", got[1])
	}
}

func TestANewReaderGetsTheNewestLimitsAndSnapshotInTheOrderTheyCame(t *testing.T) {
	h, _, _ := newTestHub(t, "a:1")
	h.upstream("a:1", upFrame(0, ev("hello"), ev("limits", "n", "1"), ev("kv.snapshot", "n", "1")))
	h.upstream("a:1", upFrame(1, ev("limits", "n", "2")))
	got := queued(t, h.join())
	want := []string{`{"type":"hello"}`, `{"type":"kv.snapshot","n":1}`, `{"type":"limits","n":2}`}
	if len(got) != 1 || len(got[0].Events) != len(want) {
		t.Fatalf("got %+v, want one frame of %v", got, want)
	}
	for i, e := range got[0].Events {
		if string(e) != want[i] {
			t.Fatalf("event %d is %s, want %s", i, e, want[i])
		}
	}
}

func TestANewHelloForgetsTheOldLimits(t *testing.T) {
	h, _, _ := newTestHub(t, "a:1")
	h.upstream("a:1", upFrame(0, ev("hello", "n", "1"), ev("limits")))
	h.upstream("a:1", upFrame(1, ev("hello", "n", "2")))
	got := queued(t, h.join())
	if len(got) != 1 || !slices.Equal(types(got[0]), []string{"hello"}) {
		t.Fatalf("got %+v, want only the new hello", got)
	}
}

func TestASlowReaderLosesItsOldestFramesAsAGap(t *testing.T) {
	h, _, m := newTestHub(t, "a:1")
	r := h.join()
	for i := range readerQueue + 3 {
		h.upstream("a:1", upFrame(uint64(i), ev("step"), ev("step")))
	}
	got := queued(t, r)
	if len(got) != readerQueue || got[0].Seq != 3 || got[len(got)-1].Seq != readerQueue+2 {
		t.Fatalf("kept %d frames, seq %d to %d; want the newest %d", len(got), got[0].Seq, got[len(got)-1].Seq, readerQueue)
	}
	if n := m.TelemetryDroppedTotal(); n != 6 {
		t.Fatalf("dropped %d events, want 6", n)
	}
}

func TestALostHelloOrSnapshotIsSentAgainAtTheNextTick(t *testing.T) {
	for _, tc := range []struct {
		name  string
		first []json.RawMessage
		want  []string
	}{
		{"hello", []json.RawMessage{ev("hello"), ev("kv.snapshot")}, []string{"hello", "kv.snapshot"}},
		{"snapshot", []json.RawMessage{ev("kv.snapshot")}, []string{"kv.snapshot"}},
		{"limits", []json.RawMessage{ev("limits")}, []string{"limits"}},
		{"neither", []json.RawMessage{ev("step")}, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			h, _, _ := newTestHub(t, "a:1")
			h.upstream("a:1", upFrame(0, ev("hello"), ev("kv.snapshot")))
			r := h.join()
			_ = queued(t, r)
			h.upstream("a:1", upFrame(1, tc.first...))
			for i := range readerQueue {
				h.upstream("a:1", upFrame(uint64(i+2), ev("step")))
			}
			h.tick()
			var got []wire
			for _, w := range queued(t, r) {
				if w.Replica == "a:1" {
					got = append(got, w)
				}
			}
			last := got[len(got)-1]
			if tc.want == nil {
				if last.Seq != readerQueue+1 {
					t.Fatalf("a repair frame was sent: %v", types(last))
				}
				return
			}
			if last.Seq != readerQueue+2 || !slices.Equal(types(last), tc.want) {
				t.Fatalf("last frame seq %d holds %v, want the repair %v after seq %d", last.Seq, types(last), tc.want, readerQueue+1)
			}
		})
	}
}

func routerEvents(t *testing.T, frames []wire) []map[string]any {
	t.Helper()
	var out []map[string]any
	for _, f := range frames {
		if f.Replica != RouterTag {
			t.Fatalf("frame from %s, want only router frames", f.Replica)
		}
		for _, e := range f.Events {
			var m map[string]any
			if err := json.Unmarshal(e, &m); err != nil {
				t.Fatal(err)
			}
			out = append(out, m)
		}
	}
	return out
}

func TestTheRouterSendsAReplicaOnlyWhenItChanges(t *testing.T) {
	h, pool, _ := newTestHub(t, "a:1", "b:2")
	r := h.join()
	h.tick()
	got := routerEvents(t, queued(t, r))
	if len(got) != 2 || got[0]["replica"] != "a:1" || got[0]["healthy"] != false || got[0]["in_flight"] != 0.0 || got[0]["breaker"] != "closed" {
		t.Fatalf("first tick sent %v, want both replicas down, idle, closed", got)
	}
	h.tick()
	if got := queued(t, r); len(got) != 0 {
		t.Fatalf("a tick with no change sent %d frames", len(got))
	}
	b := pool.Replicas()[1]
	b.SetHealthy(true)
	lease, _ := pool.Pick(nil, nil)
	h.tick()
	got = routerEvents(t, queued(t, r))
	if len(got) != 1 || got[0]["type"] != "router.replica" || got[0]["replica"] != "b:2" || got[0]["healthy"] != true || got[0]["in_flight"] != 1.0 {
		t.Fatalf("sent %v, want b healthy with one request", got)
	}
	for range routing.DefaultBreaker.Failures - 1 {
		lease.Done(routing.Failed)
		lease, _ = pool.Pick(nil, nil)
	}
	lease.Done(routing.Failed)
	h.tick()
	got = routerEvents(t, queued(t, r))
	if len(got) != 1 || got[0]["breaker"] != "open" || got[0]["in_flight"] != 0.0 {
		t.Fatalf("sent %v, want b's breaker open", got)
	}
}

func TestANewReaderGetsEveryReplicaAsTheRouterLastSentIt(t *testing.T) {
	h, _, _ := newTestHub(t, "a:1", "b:2")
	h.tick()
	got := queued(t, h.join())
	if len(got) != 1 || len(routerEvents(t, got)) != 2 {
		t.Fatalf("a new reader got %d frames, want one router frame with both replicas", len(got))
	}
}

func TestADecisionReachesTheNextRouterFrame(t *testing.T) {
	h, pool, _ := newTestHub(t, "a:1", "b:2")
	h.tick()
	r := h.join()
	_ = queued(t, r)
	b := pool.Replicas()[1]
	h.decided(stamped{Decision{Rid: "q7", Replica: b, Rule: routing.ByPrefix, Matched: 3, Retry: true}, h.start.Add(1500 * time.Microsecond)})
	h.decided(stamped{Decision{Rid: "q8", Replica: b}, h.start.Add(2 * time.Millisecond)})
	h.decided(stamped{Decision{Rid: "q9", Replica: b, Rule: routing.ByRoundRobin}, h.start.Add(3 * time.Millisecond)})
	h.tick()
	frames := queued(t, r)
	got := routerEvents(t, frames)
	want := []map[string]any{
		{"type": "router.decision", "t": 1.5, "rid": "q7", "replica": "b:2", "kind": "prefix", "matched_messages": 3.0, "retry": true},
		{"type": "router.decision", "t": 2.0, "rid": "q8", "replica": "b:2", "kind": "least_load", "matched_messages": 0.0, "retry": false},
		{"type": "router.decision", "t": 3.0, "rid": "q9", "replica": "b:2", "kind": "round_robin", "matched_messages": 0.0, "retry": false},
	}
	if fmt.Sprint(got) != fmt.Sprint(want) {
		t.Fatalf("router events %v, want %v", got, want)
	}
	if frames[0].Seq != 1 {
		t.Fatalf("router frame seq %d, want 1 after the reader's first", frames[0].Seq)
	}
}

func TestALostRouterFrameIsRepairedWithEveryReplica(t *testing.T) {
	h, _, _ := newTestHub(t, "a:1", "b:2")
	r := h.join()
	h.tick() // the router frame, oldest in the queue
	for i := range readerQueue {
		h.upstream("a:1", upFrame(uint64(i), ev("step")))
	}
	h.tick()
	got := queued(t, r)
	if n := len(routerEvents(t, got[len(got)-1:])); n != 2 {
		t.Fatalf("repair holds %d replicas, want 2", n)
	}
}

func TestDecidedNeverBlocksAndCountsWhatItDrops(t *testing.T) {
	pool := routing.NewPool([]string{"a:1"}, routing.DefaultBreaker, routing.PrefixAware)
	m := metrics.New(pool)
	f := &Fan{decisions: make(chan stamped, 2), metrics: m}
	done := make(chan struct{})
	go func() {
		for range 5 {
			f.Decided(Decision{Rid: "q", Replica: pool.Replicas()[0]})
		}
		close(done)
	}()
	select {
	case <-done:
	case <-time.After(time.Second):
		t.Fatal("Decided blocked on a full queue")
	}
	if n := m.TelemetryDroppedTotal(); n != 3 {
		t.Fatalf("counted %d dropped decisions, want 3", n)
	}
	if n := f.lost.Load(); n != 3 {
		t.Fatalf("the next router frame would report %d dropped, want 3", n)
	}
	var nilFan *Fan
	nilFan.Decided(Decision{Replica: pool.Replicas()[0]})
}

func TestARouterFrameReportsTheDecisionsDropped(t *testing.T) {
	h, _, _ := newTestHub(t, "a:1")
	h.tick()
	r := h.join()
	_ = queued(t, r)
	h.lost.Add(4)
	h.tick()
	got := queued(t, r)
	if len(got) != 1 || got[0].Dropped != 4 || len(got[0].Events) != 0 {
		t.Fatalf("got %+v, want one empty router frame with dropped 4", got)
	}
}
