// mates: the Context section of OpenCode's side panel, with "$X saved" in place of OpenCode's
// "$0.00 spent" (a local model has no price, so that line was always $0.00). Wai, 2026-12-01:
// "replace it with the estimated cost per token of the leader / and change the label to $X saved".
// Saved = this session's tokens priced at the lead's model ("the rate should be whatever model the
// leader is using"; saved.js, mates/leadprice.py). Ollama reports no caching, so each request's input is
// split the way a cached Claude request would bill it: what the previous request already held
// (its input and output) at the cache-read price, the rest at the input price. tui.json turns
// OpenCode's own section off. Anything unexpected leaves the panel without this section.
import { BoxRenderable, TextRenderable } from "@opentui/core"
import { leadPrice, saved } from "./saved.js"

const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" })

export function contextFigures(api, sessionID) {
  const messages = api.state.session.messages(sessionID) ?? []
  const last = messages.findLast?.((m) => m.role === "assistant" && m.tokens?.output > 0)
  let tokens = 0
  let percent = null
  if (last) {
    const t = last.tokens
    tokens = t.input + t.output + t.reasoning + (t.cache?.read ?? 0) + (t.cache?.write ?? 0)
    const model = api.state.provider.find((p) => p.id === last.providerID)?.models?.[last.modelID]
    percent = model?.limit?.context ? Math.round((tokens / model.limit.context) * 100) : null
  }
  return { tokens, percent: percent ?? 0, saved: saved(messages, leadPrice()) }
}

export default {
  id: "mates-context",
  tui: async (api) => {
    api.slots.register({
      order: 60,
      slots: {
        sidebar_content(_ctx, props) {
          try {
            const theme = api.theme?.current ?? {}
            const box = new BoxRenderable(api.renderer, { flexDirection: "column", flexShrink: 0 })
            const head = new TextRenderable(api.renderer, { content: "Context", fg: theme.text })
            const lines = new TextRenderable(api.renderer, { content: "", fg: theme.textMuted })
            box.add(head)
            box.add(lines)
            const update = () => {
              try {
                const f = contextFigures(api, props?.session_id)
                const text = `${f.tokens.toLocaleString()} tokens\n${f.percent}% used\n${money.format(f.saved)} saved`
                if (lines.content !== text) lines.content = text
              } catch {}
            }
            update()
            const timer = setInterval(update, 3000)
            timer.unref?.()
            return box
          } catch {
            return undefined
          }
        },
      },
    })
  },
}
