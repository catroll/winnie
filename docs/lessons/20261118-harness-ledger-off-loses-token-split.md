# The harness turned the usage ledger off, so the token split is gone

Signal: `AssistantService.chat()` returns `reply.usage_tokens` with a single
total; a run measured with `UsageLedger(..., enabled=False)` leaves no record,
and the input / cached-input / output split of that run cannot be recovered
afterwards. Only the real ledger (`data/usage/usage-YYYY-MM.jsonl`) carries
`input_tokens`, `cached_input_tokens`, `output_tokens`,
`reasoning_tokens`, `total_tokens`, and `detail.tools_offered`.

## Why it matters

`reply.usage_tokens` is `sum(ChatResult.usage.quantity)`, and in `winnie-llm`
`quantity` is built from `parse_usage()`'s **total** (`chat.py:573`). The
classes exist only in the `UsageEvent` that `_record()` appends to the ledger
(`packages/winnie-llm/src/winnie_llm/chat.py:360-394`); a disabled sink returns
before writing (`winnie_core/usage/ledger.py`, `record()` → `if not self.enabled:
return`). An experiment run with the sink off can report "16,305 tokens" and
nothing more.

## The check

- Measuring cost, cache hit rate or a regression's token shape: run with the
  ledger **on**, pointed at a scratch root (`HARNESS_LEDGER=/tmp/…`), and read
  the JSONL afterwards. A scratch root keeps test traffic off the console's
  usage page.
- If the sink must stay off, capture the vendor `usage` object next to the run
  (the raw response or a wrapper that prints it) before the process ends.
- Do not re-derive the split from `total_tokens`: DeepSeek's total already
  includes cached prompt tokens, so `total - output` is prompt, not uncached
  input.

## Reference numbers (2026-11-18, `deepseek-flash`, same question)

- 2-tool turn, new engine: uncached input 2,447 + cached input 13,824 =
  prompt 16,271 (85.0% cache hit) + output 654 (120 reasoning) = 16,925 total.
- 1-tool turn: 5,247 + 4,224 = 9,471 prompt (44.6%) + 397 output = 9,868.
- Old budget-exhausted turns (real ledger): 70,423 and 69,322 total, with no
  answer produced.

The cache split is DeepSeek's automatic prefix cache: a call right after an
identical prefix reports `cached_input_tokens > 0`, a cold first call reports 0.
Report the hit rate with that caveat, not as a constant.
