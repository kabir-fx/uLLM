package proxy

import (
	"encoding/binary"
	"encoding/json"
	"hash/maphash"
)

// promptOptions are the request fields besides messages that change the prompt the engine
// renders, or keep its cache apart (decision 0048).
type promptOptions struct {
	Tools              json.RawMessage `json:"tools"`
	ToolChoice         json.RawMessage `json:"tool_choice"`
	ChatTemplateKwargs json.RawMessage `json:"chat_template_kwargs"`
	CacheSalt          json.RawMessage `json:"cache_salt"`
}

// prefixKeys gives a chat request one key per message, each naming the messages up to it
// and the prompt options: a chained hash of the compacted JSON (decision 0048). A body that
// is not an object with a non-empty messages list has none.
func prefixKeys(seed maphash.Seed, body []byte) []uint64 {
	var req struct {
		Messages []json.RawMessage `json:"messages"`
		promptOptions
	}
	if json.Unmarshal(body, &req) != nil || len(req.Messages) == 0 {
		return nil
	}
	// Marshal compacts raw JSON that Unmarshal has already checked, so it cannot fail.
	options, _ := json.Marshal(req.promptOptions)
	key := maphash.Bytes(seed, options)
	keys := make([]uint64, len(req.Messages))
	for i, m := range req.Messages {
		message, _ := json.Marshal(m)
		key = maphash.Bytes(seed, append(binary.LittleEndian.AppendUint64(nil, key), message...))
		keys[i] = key
	}
	return keys
}
