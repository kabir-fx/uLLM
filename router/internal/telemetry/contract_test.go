package telemetry

import (
	"bytes"
	"flag"
	"os"
	"testing"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/routing"
)

var update = flag.Bool("update", false, "rewrite testdata/frames.jsonl")

// hello is a C2 hello as `ullm serve --fake` sends it.
const hello = `{"type":"hello","t":0.0,"replica":"r1","model":"fake","source":"engine","version":"0.0.0","commit":null,` +
	`"epoch_unix_ms":0,"limits":{"max_num_seqs":16,"max_prefill_tokens":2048,"max_model_len":4096},` +
	`"kv":{"block_size":16,"num_blocks":4,"capacity_tokens":64},"machine":null}`

// TestTheRoutersFramesAreTheCommittedOnes writes one scripted run's frames. A pytest checks
// each line against C2 (tests/unit/test_router_frames.py), so the Go and Python sides agree.
func TestTheRoutersFramesAreTheCommittedOnes(t *testing.T) {
	h, pool, _ := newTestHub(t, "127.0.0.1:8001", "127.0.0.1:8002")
	clock := h.start
	h.now = func() time.Time { return clock }
	r := h.join()
	h.upstream("127.0.0.1:8001", upFrame(0, []byte(hello)))
	clock = clock.Add(66667 * time.Microsecond)
	h.tick()
	a, b := pool.Replicas()[0], pool.Replicas()[1]
	a.SetHealthy(true)
	h.decided(stamped{Decision{Rid: "q0", Replica: a}, clock.Add(time.Millisecond)})
	h.decided(stamped{Decision{Rid: "q1", Replica: b, Rule: routing.ByPrefix, Matched: 2, Retry: true}, clock.Add(2 * time.Millisecond)})
	h.lost.Add(1)
	clock = clock.Add(66667 * time.Microsecond)
	h.tick()
	var got bytes.Buffer
	for {
		select {
		case o := <-r.q:
			got.Write(o.data)
			got.WriteByte('\n')
			continue
		default:
		}
		break
	}
	const path = "testdata/frames.jsonl"
	if *update {
		if err := os.WriteFile(path, got.Bytes(), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	want, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("%v; run go test ./internal/telemetry -run Committed -update", err)
	}
	if !bytes.Equal(got.Bytes(), want) {
		t.Fatalf("frames changed; check them and run with -update\ngot:\n%s\nwant:\n%s", got.Bytes(), want)
	}
}
