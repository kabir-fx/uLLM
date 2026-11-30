// Package health checks each replica's GET /health and is the only writer of its health
// flag (R2, decision 0045).
package health

import (
	"context"
	"io"
	"net/http"
	"sync"
	"time"

	"github.com/kabir-fx/uLLM/router/internal/routing"
)

// Misses is how many failed checks in a row take a replica down (R2).
const Misses = 3

// Run checks every replica at once and then every interval, until ctx ends. A check
// that fails, answers other than 200, or takes longer than interval is a miss.
func Run(ctx context.Context, pool *routing.Pool, interval time.Duration, client *http.Client) {
	var wg sync.WaitGroup
	for _, r := range pool.Replicas() {
		wg.Go(func() { watch(ctx, r, interval, client) })
	}
	wg.Wait()
}

func watch(ctx context.Context, r *routing.Replica, interval time.Duration, client *http.Client) {
	tick := time.NewTicker(interval)
	defer tick.Stop()
	missed := 0
	for {
		if check(ctx, r.Addr, interval, client) {
			missed = 0
			r.SetHealthy(true)
		} else if missed++; missed >= Misses {
			r.SetHealthy(false)
		}
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
	}
}

func check(ctx context.Context, addr string, timeout time.Duration, client *http.Client) bool {
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://"+addr+"/health", nil)
	if err != nil {
		return false
	}
	resp, err := client.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body) // a drained body lets the connection be reused
	return resp.StatusCode == http.StatusOK
}
