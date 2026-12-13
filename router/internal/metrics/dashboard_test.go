package metrics

import (
	"encoding/json"
	"os"
	"regexp"
	"strconv"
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
	New(routing.NewPool([]string{"127.0.0.1:8001"}, routing.DefaultBreaker, routing.PrefixAware)).Render(&out)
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

// Grafana 12.3 draws a state timeline in the thresholds color mode as one band per threshold
// and never applies its value mappings, so the panel must color by the mappings.
func TestTheBreakerPanelNamesEachState(t *testing.T) {
	raw, err := os.ReadFile(dashboard)
	if err != nil {
		t.Fatal(err)
	}
	var d struct {
		Panels []struct {
			Title       string `json:"title"`
			FieldConfig struct {
				Defaults struct {
					Color struct {
						Mode string `json:"mode"`
					} `json:"color"`
					Mappings []struct {
						Options map[string]struct {
							Text string `json:"text"`
						} `json:"options"`
					} `json:"mappings"`
				} `json:"defaults"`
			} `json:"fieldConfig"`
		} `json:"panels"`
	}
	if err := json.Unmarshal(raw, &d); err != nil {
		t.Fatal(err)
	}
	for _, p := range d.Panels {
		if p.Title != "Breaker state" {
			continue
		}
		def := p.FieldConfig.Defaults
		if def.Color.Mode == "thresholds" {
			t.Error("the thresholds color mode hides the value mappings")
		}
		for s := routing.Closed; s <= routing.Open; s++ {
			found := false
			for _, m := range def.Mappings {
				found = found || m.Options[strconv.Itoa(int(s))].Text == s.String()
			}
			if !found {
				t.Errorf("no mapping of %d to %q", s, s)
			}
		}
		return
	}
	t.Fatal("no Breaker state panel")
}
