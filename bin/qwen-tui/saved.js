// mates: what a Qwen session would have cost at the lead's price (context.js shows it as "$X saved").
// The lead's model is Claude Opus 5.5: $4 per million input tokens, $0.20 cache read, $20 output.
const PER_TOKEN = { input: 4 / 1e6, cacheRead: 0.2 / 1e6, output: 20 / 1e6 }  // Opus 5.5, $ per token

export function saved(messages) {
  let total = 0
  let held = 0  // what the previous request's context held: a cache hit for the next one
  for (const m of messages ?? []) {
    const t = m?.role === "assistant" ? m.tokens : null
    if (!t) continue
    const input = (t.input ?? 0) + (t.cache?.read ?? 0) + (t.cache?.write ?? 0)
    const out = (t.output ?? 0) + (t.reasoning ?? 0)
    if (input + out === 0) continue
    const hit = Math.min(held, input)
    total += hit * PER_TOKEN.cacheRead + (input - hit) * PER_TOKEN.input + out * PER_TOKEN.output
    held = input + out
  }
  return total
}

