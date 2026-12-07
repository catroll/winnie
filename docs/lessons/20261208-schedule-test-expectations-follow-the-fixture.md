# Assert the fixture's real bytes, not what you remember writing

2026-12-08, `packages/winnie-schedule` tests. Seven of the tests added with
`add --note` / `update --replace-note` failed on the first run, every one of
them on an assumption about the shared fixture rather than on the code.

## Signal

```
AssertionError: assert '家用账簿支持特别预算' == '[money] 家用账簿支持特别预算'
AssertionError: assert 0 == 1                      # the long-text warning never fired
AssertionError: assert False = ....startswith('子条目属于上一行')
AssertionError: assert '    - 要点一' == '      - 要点一'   # a test pinning the old constant
```

Three distinct causes:

- `[money]` passed in `text` came back without the tag. The parser lifts
  `[tag]` out of the body into `Event.tags`, so a round-trip through the parser
  can never give it back inside `text`.
- `Event.note` is **dedented** (`dedent` over the continuation block), so a
  block whose file lines start with `    - ` starts with `-   ` in the model.
  The file keeps the indent; the model does not.
- Two `str.replace` calls on `WEEK_TEXT` matched nothing — the fixture line is
  `-   [x] ... 已完成事项 [记录](...)`, not `-   [ ] ... 已完成事项` — so the
  "long text" was never written and the warning test asserted a fact about a
  file it had not built.

## The rule

A test that checks an editor has two layers, and they need different
assertions:

- **Content** — assert the parsed model (`event.text`, `event.tags`,
  `event.note`), which is the normalized view.
- **Layout** — assert `path.read_text()`, the only place indentation and byte
  order exist.

Do not cross them: expecting `text` to hold a tag, or `note` to hold the file's
indent, fails for reasons unrelated to the change under test.

When a test edits a fixture with `replace()`, assert the edit landed before
asserting on its consequences (`assert needle in text`). A silent no-op
replacement turns the test into a tautology.

Same failure one level up: the corpus test that checks the length warning
against the real tree would pass with `total == 0` — every file warning-free
and the assertion vacuous. It asserts `total > 0` for that reason.
