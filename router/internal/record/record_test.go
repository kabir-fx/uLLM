package record

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

type line struct {
	OffsetMs float64         `json:"offset_ms"`
	Body     json.RawMessage `json:"body"`
}

func lines(t *testing.T, data []byte) []line {
	t.Helper()
	var out []line
	sc := bufio.NewScanner(bytes.NewReader(data))
	sc.Buffer(nil, 1<<20)
	for sc.Scan() {
		var l line
		dec := json.NewDecoder(bytes.NewReader(sc.Bytes()))
		dec.DisallowUnknownFields()
		if err := dec.Decode(&l); err != nil {
			t.Fatalf("line %q: %v", sc.Text(), err)
		}
		out = append(out, l)
	}
	return out
}

func TestALineHoldsTheOffsetAndTheCompactedBody(t *testing.T) {
	var buf bytes.Buffer
	start := time.Unix(100, 0)
	r := New(&buf, start, &bytes.Buffer{})
	r.Record(start.Add(1500*time.Microsecond), []byte("{\n  \"messages\": [ {\"role\": \"user\", \"content\": \"a\\nb\"} ]\n}"))
	n, err := r.Close()
	if n != 1 || err != nil {
		t.Fatalf("Close = %d, %v", n, err)
	}
	want := `{"offset_ms":1.500,"body":{"messages":[{"role":"user","content":"a\nb"}]}}` + "\n"
	if buf.String() != want {
		t.Fatalf("got %q, want %q", buf.String(), want)
	}
}

func TestABodyThatIsNotJSONIsSkippedAndLogged(t *testing.T) {
	var buf, log bytes.Buffer
	r := New(&buf, time.Now(), &log)
	r.Record(time.Now(), []byte(`{"messages": [`))
	n, err := r.Close()
	if n != 0 || err != nil || buf.Len() != 0 {
		t.Fatalf("Close = %d, %v; wrote %q", n, err, buf.String())
	}
	if !strings.Contains(log.String(), "not JSON") {
		t.Fatalf("log %q does not say the body was skipped", log.String())
	}
}

func TestConcurrentRequestsEachGetOneWholeLine(t *testing.T) {
	var buf bytes.Buffer
	start := time.Now()
	r := New(&buf, start, &bytes.Buffer{})
	const n = 64
	var wg sync.WaitGroup
	for i := range n {
		wg.Add(1)
		go func() {
			defer wg.Done()
			body := fmt.Sprintf(`{"messages":[{"role":"user","content":%q}]}`, strings.Repeat("x", 4096+i))
			r.Record(start.Add(time.Duration(i)*time.Millisecond), []byte(body))
		}()
	}
	wg.Wait()
	if got, err := r.Close(); got != n || err != nil {
		t.Fatalf("Close = %d, %v", got, err)
	}
	seen := map[float64]bool{}
	for _, l := range lines(t, buf.Bytes()) {
		seen[l.OffsetMs] = true
	}
	if len(seen) != n {
		t.Fatalf("%d distinct lines, want %d", len(seen), n)
	}
}

type failAfter struct {
	ok int
}

func (f *failAfter) Write(p []byte) (int, error) {
	if f.ok == 0 {
		return 0, errors.New("disk full")
	}
	f.ok--
	return len(p), nil
}

func TestTheFirstWriteErrorStopsTheRecordAndCloseReportsIt(t *testing.T) {
	var log bytes.Buffer
	w := &failAfter{ok: 1}
	r := New(w, time.Now(), &log)
	for range 3 {
		r.Record(time.Now(), []byte(`{}`))
	}
	n, err := r.Close()
	if n != 1 || err == nil || !strings.Contains(err.Error(), "disk full") {
		t.Fatalf("Close = %d, %v; want 1 line and the write error", n, err)
	}
	if strings.Count(log.String(), "disk full") != 1 {
		t.Fatalf("log %q: want the error once", log.String())
	}
}

func TestOpenRefusesAnExistingFileAndCreatesAPrivateOne(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "trace.jsonl")
	r, err := Open(path, time.Now(), &bytes.Buffer{})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := r.Close(); err != nil {
		t.Fatal(err)
	}
	info, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	if perm := info.Mode().Perm(); perm != 0o600 {
		t.Fatalf("mode %o, want 600", perm)
	}
	if _, err := Open(path, time.Now(), &bytes.Buffer{}); !errors.Is(err, os.ErrExist) {
		t.Fatalf("second Open: %v, want ErrExist", err)
	}
}
