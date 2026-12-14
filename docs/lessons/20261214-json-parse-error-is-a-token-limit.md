# A structured-output call fails with "did not contain valid JSON" at exactly `max_tokens`

**Signal.** Meeting minutes stopped generating on 2026-12-14. The service log
ended in `ValueError: model response did not contain valid JSON: '{"summary":…
'`, and the meeting was `failed` at stage `minutes`. The usage ledger for the
same three calls showed `output_tokens` of 4096, 3709 and 4096 against
`reasoning_tokens` of 3624, 2641 and 3261 — the first and third sat exactly on
the 4096 `max_tokens` cap.

**Cause.** The capability never declared a thinking mode, so the request sent no
`thinking` field and DeepSeek's default (thinking on) applied. The chain of
thought is billed and counted inside `max_tokens`, so a 1,801-character
transcript left almost no room for the JSON. The JSON parser was the first thing
to notice, and its message blamed the content instead of the budget.

**Fix.** Declare `thinking=False` on the capability (`FeatureSpec`), the same
way the news stages do. Carry the provider's `finish_reason` on the result and,
when it is `length`, raise an error that names `max_output_tokens` and the
chunk-size setting. Note that `ChatClient.complete()` drops `finish_reason`;
a caller that needs it must use `chat()`.

**Generalisable.** Two checks catch this class of failure, and both are cheap:

1. **Read the token split before believing a parse error.** A structured-output
   failure whose `output_tokens` equals `max_tokens` is a truncation, not a
   format problem; `reasoning_tokens` says whether a chain of thought ate it.
2. **A capability that wants JSON should state `thinking=False`.** The default
   is not "no thinking" on every supplier, and silence means "whatever the
   supplier prefers".

The lesson generalises past this project: any LLM call whose answer must parse
should either disable reasoning or budget for it explicitly, and its error path
should distinguish "cut off" from "malformed".
