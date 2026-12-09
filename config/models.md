# Models

Reference for the router and for every agent. Edit freely; the router reads this file.
Model IDs marked TBD are filled in after running `agy models` on the PC (step 1).

## Claude (via Claude Code, `claude -p`, Pro subscription)

Quota: shared 5-hour window plus a weekly cap, shared with Ron's normal Claude chat use.
Opus burns the quota several times faster than Sonnet.

### claude-opus-5-5 (alias: opus)
- Strengths: deepest reasoning, architecture and system design, multi-step planning,
  critical review of ideas and code, catching subtle flaws, long-context synthesis (1M tokens).
- Weaknesses: slowest and most quota-expensive. Overkill for lookups and simple edits.
- Use for: planning a build, business strategy decisions, the critic role, hard debugging,
  final review before something is delivered to a client.

### claude-sonnet-5-5 (alias: sonnet)
- Strengths: strong coding, fast, reliable tool use and file editing, good writing.
- Weaknesses: shallower than Opus on open-ended strategy and long chains of reasoning.
- Use for: writing and editing code from an agreed plan, drafting documents and emails,
  medium analysis, most day-to-day agent work.

### claude-haiku-5-5 (alias: haiku)
- Strengths: very fast and cheap on quota.
- Weaknesses: weaker reasoning, misses nuance.
- Use for: classification, routing decisions, formatting, short summaries, extracting fields.

## Gemini (via Antigravity CLI, `agy -p`, Google AI Pro subscription)

Quota: refreshed every 5 hours up to a weekly limit. Separate from the Claude quota,
so offloading work here protects Claude capacity.

Available IDs (from `agy models`): gemini-4-neon-{low,medium,high,xhigh}, gemini-4-carbon-{low,medium,high}.
The suffix is reasoning effort: higher is smarter, slower, and uses more quota.

### gemini-deep (gemini-4-carbon-high)
- Strengths: Google's tier for the hardest long-horizon, multi-step work. 1M context.
- Weaknesses: much slower than Neon and heavier on quota.
- Use for: deep research only, when depth matters more than speed.

### gemini-pro (gemini-4-neon-high)
- Strengths: close to Carbon in intelligence but several times faster. Long context (1M),
  reads many documents at once, strong multimodal input (images, PDFs, screenshots).
- Weaknesses: can sound confident when wrong; the critic checks important claims.
- Use for: research, market and competitor analysis, summarizing large material.

### gemini-fast (gemini-4-hydrogen-medium)
- Strengths: Google's tier for quick everyday requests. Fast, light on quota.
- Weaknesses: shallow reasoning.
- Use for: quick lookups, first-pass summaries, brainstorming lists.

## Claude through Antigravity (`agy -p --model claude-...`)

Antigravity also serves Claude Opus 5.5 and Sonnet 5.5 (low/medium/high), billed to the
Google AI Pro quota, not the Claude Pro quota. Same models, second quota pool.
- claude-opus-via-agy (claude-opus-5-5-high): fallback for every Opus task.
- claude-sonnet-via-agy (claude-sonnet-5-5-medium): fallback for every Sonnet task.
- Rule: when the Claude Pro quota runs out, move Claude work here before downgrading to a
  different model family.

Not used: gemini-pro-orchestrator* (Antigravity's own agent orchestrators; our manager does this job).

## General rules
- Start with the cheapest model that can do the task well; escalate only if the output is weak.
- Never use a fast model for a decision Ron will act on with money or time.
- If one provider's quota is exhausted, fall back to the equivalent tier of the other provider
  and say so in the answer.
