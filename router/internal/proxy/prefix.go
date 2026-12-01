package proxy

import (
	"encoding/binary"
	"encoding/json"
	"hash/maphash"
)

// MaxPrefixKeys bounds the keys of one request, which the pool records under its lock.
// 4,096 messages of 10 tokens fill Qwen3's 40,960-token context (decision 0048).
const MaxPrefixKeys = 4096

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
// is not an object with a non-empty messages list, or has over MaxPrefixKeys messages, has none.
func prefixKeys(seed maphash.Seed, body []byte) []uint64 {
	var req struct {
		Messages []json.RawMessage `json:"messages"`
		promptOptions
	}
	if json.Unmarshal(body, &req) != nil || len(req.Messages) == 0 || len(req.Messages) > MaxPrefixKeys {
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
