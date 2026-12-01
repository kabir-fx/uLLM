// Package record writes the request trace of record mode (R7, decision 0050): one JSON line
// per chat request, its arrival offset and its body. The file holds prompt text.
package record

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"strconv"
	"sync"
	"time"
)

// Recorder appends trace lines from any number of goroutines.
type Recorder struct {
	mu     sync.Mutex
	w      io.Writer
	closer io.Closer
	start  time.Time
	log    io.Writer
	lines  int
	err    error
}

// New writes to w, with offsets measured from start. Problems go to log.
func New(w io.Writer, start time.Time, log io.Writer) *Recorder {
	return &Recorder{w: w, start: start, log: log}
}

// Open creates path, readable by its owner only. It never replaces a trace.
func Open(path string, start time.Time, log io.Writer) (*Recorder, error) {
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return nil, err
	}
	r := New(f, start, log)
	r.closer = f
	return r, nil
}

// Record writes one request. A body that is not JSON is skipped: the engine refuses it.
// After the first write error the recorder writes nothing more.
func (r *Recorder) Record(arrival time.Time, body []byte) {
	var line bytes.Buffer
	line.WriteString(`{"offset_ms":`)
	line.WriteString(strconv.FormatFloat(float64(arrival.Sub(r.start).Microseconds())/1000, 'f', 3, 64))
	line.WriteString(`,"body":`)
	if err := json.Compact(&line, body); err != nil {
		fmt.Fprintf(r.log, "ullm-router: record: a request body is not JSON, not recorded: %v\n", err)
		return
	}
	line.WriteString("}\n")

	r.mu.Lock()
	defer r.mu.Unlock()
	if r.err != nil {
		return
	}
	// One Write per line, so a crash loses at most the line being written.
	if _, err := r.w.Write(line.Bytes()); err != nil {
		r.err = err
		fmt.Fprintf(r.log, "ullm-router: record: stopped after %d requests: %v\n", r.lines, err)
		return
	}
	r.lines++
}

// Close returns how many requests were recorded and the first write or close error.
func (r *Recorder) Close() (int, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.closer != nil {
		if err := r.closer.Close(); err != nil && r.err == nil {
			r.err = err
		}
	}
	return r.lines, r.err
}
