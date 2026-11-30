// mates: what a Qwen session would have cost at the lead's price (context.js shows it as "$X saved").
// Wai, 2026-12-01: "the rate should be whatever model the leader is using". mates writes the lead's
// model and prices (per million tokens) to /opt/mates-brief/price.json (mates/leadprice.py); until
// then, or if it is unreadable, Claude Opus 5.5's: $4 input, $0.20 cache read, $20 output.
import { readFileSync } from "node:fs"

export const FALLBACK = { model: "claude-opus-5-5", input: 4, output: 20, cache_read: 0.2 }

export function leadPrice(file = "/opt/mates-brief/price.json") {
  try {
    const p = JSON.parse(readFileSync(file, "utf8"))
    const ok = ["input", "output", "cache_read"].every((k) => typeof p[k] === "number" && p[k] >= 0 && p[k] < 1000)
    return ok ? p : FALLBACK
  } catch {
    return FALLBACK
  }
}

export function saved(messages, price = FALLBACK) {
  const per = { input: price.input / 1e6, cacheRead: price.cache_read / 1e6, output: price.output / 1e6 }
  let total = 0
  let held = 0  // what the previous request's context held: a cache hit for the next one
  for (const m of messages ?? []) {
    const t = m?.role === "assistant" ? m.tokens : null
    if (!t) continue
    const input = (t.input ?? 0) + (t.cache?.read ?? 0) + (t.cache?.write ?? 0)
    const out = (t.output ?? 0) + (t.reasoning ?? 0)
    if (input + out === 0) continue
    const hit = Math.min(held, input)
    total += hit * per.cacheRead + (input - hit) * per.input + out * per.output
    held = input + out
  }
  return total
}
