package metrics

import (
	"encoding/json"
	"os"
	"regexp"
	"strings"
	"testing"

	"github.com/kabir-fx/uLLM/router/internal/routing"
)

// O3: the provisioned Grafana dashboard reads only router series that Render writes.
// tests/unit/test_dashboard.py checks the engine's names the same way.
const dashboard = "../../../deploy/grafana/dashboards/ullm.json"

var routerName = regexp.MustCompile(`\bullm_router_\w+`)

func TestEveryRouterSeriesTheDashboardQueriesIsExported(t *testing.T) {
	raw, err := os.ReadFile(dashboard)
	if err != nil {
		t.Fatal(err)
	}
	var d struct {
		Panels []struct {
			Targets []struct {
				Expr string `json:"expr"`
			} `json:"targets"`
		} `json:"panels"`
	}
	if err := json.Unmarshal(raw, &d); err != nil {
		t.Fatal(err)
	}
	var out strings.Builder
	New(routing.NewPool([]string{"127.0.0.1:8001"}, routing.DefaultBreaker)).Render(&out)
	exported := map[string]bool{}
	for _, line := range strings.Split(out.String(), "\n") {
		if name := routerName.FindString(line); name != "" && !strings.HasPrefix(line, "#") {
			exported[name] = true
		}
	}
	queried := 0
	for _, p := range d.Panels {
		for _, target := range p.Targets {
			for _, name := range routerName.FindAllString(target.Expr, -1) {
				queried++
				if !exported[name] {
					t.Errorf("the dashboard queries %s, which the router does not export", name)
				}
			}
		}
	}
	if queried == 0 {
		t.Fatal("the dashboard queries no router series")
	}
}
