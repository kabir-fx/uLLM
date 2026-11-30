package telemetry

import (
	"sync/atomic"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/metrics"
)

// Fan is the router's telemetry fan-in.
type Fan struct {
	decisions chan stamped
	metrics   *metrics.Router
	lost      atomic.Uint64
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
