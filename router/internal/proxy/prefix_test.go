package proxy

import (
	"hash/maphash"
	"net/http"
	"slices"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/kabir-fx/uLLM/router/internal/routing"
)

var testSeed = maphash.MakeSeed()

const (
	turn1 = `{"model":"m","messages":[{"role":"system","content":"Be brief."},{"role":"user","content":"Hi"}]}`
	turn2 = `{"model":"m","messages":[{"role":"system","content":"Be brief."},{"role":"user","content":"Hi"},` +
		`{"role":"assistant","content":"Hello."},{"role":"user","content":"Bye"}]}`
)

func TestTheNextTurnsKeysExtendThisTurns(t *testing.T) {
	k1, k2 := prefixKeys(testSeed, []byte(turn1)), prefixKeys(testSeed, []byte(turn2))
	if len(k1) != 2 || len(k2) != 4 || !slices.Equal(k2[:2], k1) {
		t.Fatalf("turn 1 %x, turn 2 %x", k1, k2)
	}
	if len(slices.Compact(slices.Sorted(slices.Values(k2)))) != 4 {
		t.Fatalf("two prefixes share a key: %x", k2)
	}
	other := prefixKeys(testSeed, []byte(strings.Replace(turn2, "Be brief.", "Be long.", 1)))
	for i := range other {
		if other[i] == k2[i] {
			t.Fatalf("a different first message left key %d unchanged", i)
		}
	}
}

func TestWhitespaceDoesNotChangeAKey(t *testing.T) {
	spaced := `{
  "model": "m",
  "messages": [
    { "role": "system", "content": "Be brief." },
    { "role": "user",   "content": "Hi" }
  ]
}`
	if a, b := prefixKeys(testSeed, []byte(turn1)), prefixKeys(testSeed, []byte(spaced)); !slices.Equal(a, b) {
		t.Fatalf("compact %x, spaced %x", a, b)
	}
	tools := `"tools":[{"type":"function","function":{"name":"f","parameters":{}}}],`
	spacedTools := "\"tools\": [ { \"type\": \"function\",\n  \"function\": { \"name\": \"f\", \"parameters\": {} } } ],"
	a := prefixKeys(testSeed, []byte(strings.Replace(turn1, `"model":"m",`, `"model":"m",`+tools, 1)))
	b := prefixKeys(testSeed, []byte(strings.Replace(turn1, `"model":"m",`, `"model":"m",`+spacedTools, 1)))
	if !slices.Equal(a, b) {
		t.Fatalf("compact tools %x, spaced tools %x", a, b)
	}
}

func TestEachPromptOptionChangesEveryKey(t *testing.T) {
	base := prefixKeys(testSeed, []byte(turn1))
	with := func(field string) []uint64 {
		return prefixKeys(testSeed, []byte(strings.Replace(turn1, `"model":"m",`, `"model":"m",`+field+`,`, 1)))
	}
	for _, field := range []string{
		`"tools":[{"type":"function","function":{"name":"f","parameters":{}}}]`,
		`"tool_choice":"none"`,
		`"chat_template_kwargs":{"enable_thinking":false}`,
		`"cache_salt":"tenant-a"`,
	} {
		keys := with(field)
		for i := range base {
			if keys[i] == base[i] {
				t.Fatalf("%s left key %d unchanged", field, i)
			}
		}
	}
	for _, field := range []string{`"temperature":0.7`, `"stream":true`, `"max_tokens":9`} {
		if keys := with(field); !slices.Equal(keys, base) {
			t.Fatalf("%s changed the keys, but not the prompt", field)
		}
	}
}

func TestABodyWithoutMessagesHasNoKeys(t *testing.T) {
	for _, body := range []string{``, `not json`, `[]`, `null`, `{}`, `{"messages":[]}`, `{"messages":"hi"}`} {
		if keys := prefixKeys(testSeed, []byte(body)); keys != nil {
			t.Fatalf("%q has keys %x", body, keys)
		}
	}
}

func TestTheSecondTurnGoesToTheFirstTurnsReplica(t *testing.T) {
	ok := status(200, `{"ok":true}`)
	rt := route(t, serve(t, ok), serve(t, ok))
	first := post(t, rt.url, turn1)
	read(t, first)
	second := post(t, rt.url, turn2)
	read(t, second)
	if a, b := first.Header.Get(ReplicaHeader), second.Header.Get(ReplicaHeader); a != b {
		t.Fatalf("turn 1 on %s, turn 2 on %s while it was idle", a, b)
	}
	if rt.value(t, `ullm_router_routing_decisions_total{kind="prefix"}`) != 1 ||
		rt.value(t, `ullm_router_routing_decisions_total{kind="least-load"}`) != 1 {
		t.Fatal("want one prefix decision and one least-load decision")
	}
	got := rt.decisions.all()
	if len(got) != 2 || got[0].Rule != routing.ByLeastLoad || got[0].Matched != 0 || got[1].Rule != routing.ByPrefix || got[1].Matched != 2 {
		t.Fatalf("reported %+v, want least load, then the prefix rule matching turn 1's 2 messages", got)
	}
}

func TestWhenTheOwnerFailsTheRetryGoesElsewhereAndTheKeysMoveThere(t *testing.T) {
	var down atomic.Bool
	flaky := serve(t, func(w http.ResponseWriter, r *http.Request) {
		if down.Load() {
			hangUp(w, r)
			return
		}
		status(200, `{"ok":true}`)(w, r)
	})
	other := serve(t, status(200, `{"ok":true}`))
	rt := route(t, flaky, other)
	if resp := post(t, rt.url, turn1); resp.Header.Get(ReplicaHeader) != flaky.addr {
		t.Fatalf("turn 1 on %s, want the first replica", resp.Header.Get(ReplicaHeader))
	}
	down.Store(true)
	if resp := post(t, rt.url, turn2); resp.Header.Get(ReplicaHeader) != other.addr {
		t.Fatalf("turn 2 on %s, want the retry on %s", resp.Header.Get(ReplicaHeader), other.addr)
	}
	down.Store(false)
	turn3 := strings.TrimSuffix(turn2, "]}") + `,{"role":"assistant","content":"Bye."}]}`
	if resp := post(t, rt.url, turn3); resp.Header.Get(ReplicaHeader) != other.addr {
		t.Fatalf("turn 3 on %s, want %s, which served turn 2", resp.Header.Get(ReplicaHeader), other.addr)
	}
	if flaky.hits.Load() != 2 || other.hits.Load() != 2 {
		t.Fatalf("hits %d and %d, want 2 and 2", flaky.hits.Load(), other.hits.Load())
	}
	if rt.value(t, `ullm_router_routing_decisions_total{kind="prefix"}`) != 2 {
		t.Fatal("want turn 2's first attempt and turn 3 decided by prefix")
	}
}

func TestModelsIsNotRoutedByPrefix(t *testing.T) {
	ok := status(200, `{"data":[]}`)
	rt := route(t, serve(t, ok), serve(t, ok))
	for range 2 {
		req, _ := http.NewRequest(http.MethodGet, rt.url+"/v1/models", strings.NewReader(turn1))
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		read(t, resp)
		resp.Body.Close()
	}
	if rt.value(t, `ullm_router_routing_decisions_total{kind="prefix"}`) != 0 {
		t.Fatal("GET /v1/models was routed by prefix")
	}
}

func messages(n int) []byte {
	return []byte(`{"messages":[` + strings.TrimSuffix(strings.Repeat(`{"role":"user","content":"x"},`, n), ",") + `]}`)
}

func TestARequestWithMoreMessagesThanTheCapHasNoKeys(t *testing.T) {
	if keys := prefixKeys(testSeed, messages(MaxPrefixKeys)); len(keys) != MaxPrefixKeys {
		t.Fatalf("%d keys for %d messages", len(keys), MaxPrefixKeys)
	}
	if keys := prefixKeys(testSeed, messages(MaxPrefixKeys+1)); keys != nil {
		t.Fatalf("%d keys for %d messages, over the cap", len(keys), MaxPrefixKeys+1)
	}
}
