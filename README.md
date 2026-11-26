# diffbrief

[![tests](https://github.com/mohamed-elshamy-ai/diffbrief/actions/workflows/tests.yml/badge.svg)](https://github.com/mohamed-elshamy-ai/diffbrief/actions/workflows/tests.yml)
![tests-14 passing](https://img.shields.io/badge/tests-23%20passing-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Turn a git diff into a short human review brief. Deterministic, offline, no API key, no LLM: it reads the structure of the diff, not the intent of the code.

AI coding assistants now produce PRs faster than anyone can read them. diffbrief answers the first review question in seconds: **what actually changed, and what should I look at first?**

```bash
git diff main...HEAD | python3 diffbrief.py
```

## What it tells you

- **Per file**: added/removed lines, new / deleted / renamed.
- **Symbols**: functions and classes added, removed, or touched (Python and JavaScript/TypeScript).
- **Imports** added and removed.
- **Dependency changes** from `package.json`, `requirements.txt`, `pyproject.toml`, `go.mod`, `Cargo.toml`.
- **Config/env keys touched** with values hidden.
- **Risk flags**: possible secrets (always masked in output), debug statements (`print`, `console.log`, `breakpoint`), risky calls (`eval`, `os.system`, `innerHTML =`, ...), new TODO/FIXME notes, deleted test files.
- **Test awareness** (from the diff alone): new test functions added, and for every changed source file whether a test file in the same diff matches it (by file name or by naming one of its changed symbols). A logic change with no matching test change is flagged `untested`. It cannot see tests that were not touched, so it says "no matching test change in this diff", not "untested code".
- **Impact analysis (Python, needs a checkout)**: pass `--repo DIR` (or run inside a git checkout). For every Python function or class that the diff removes or changes, diffbrief parses the other `.py` files in the repo and lists where the name is still used (calls, attribute uses, imports). A removed symbol that is still referenced elsewhere is flagged `still_used`. Name-based, not type-resolved: common names can over-match, dynamic calls (`getattr`, plugins) and non-Python files are invisible, and files that are part of the diff are not scanned. Treat it as a pointer to check, not proof of breakage.
- **Review signals (soft)**: patterns that often show up in fast, assistant-written changes: an `except` that swallows the error, empty `catch`, placeholder or `NotImplementedError` code, comment-heavy additions, and (with `--repo`) Python imports that are never used or that are not stdlib, not in the repo and not in any dependency file. These are **quality signals for the reviewer. diffbrief does not detect who or what wrote the code**, and humans write all of these too. Each one is printed as `signal: ...` so it is never mistaken for a finding.
- **"Review first" list**: the flagged files, so a reviewer starts where it matters.

## Real example

Run on a real commit from [pallets/click](https://github.com/pallets/click/commit/a46a95c733) (`sample-click.diff`, included in this repo):

```
diffbrief: 6 file(s), +174 -141

* src/click/_textwrap.py (modified, +8 -94)
  removed: _handle_long_word, _truncate_visible
  changed: _wrap_chunks
  imports removed: ._compat
* tests/test_formatting.py (modified, +146 -17)
  added: test_help_formatter_keeps_words_whole, test_wrap_text_keeps_words_whole, ...
  imports added: threading
...
```

### Impact example

`sample-removed-click.diff` is a **constructed** change (not a real commit): `strip_ansi` deleted from a checkout of pallets/click. Run with `--repo` pointing at that checkout:

```
* src/click/_compat.py (modified, +0 -2)
  removed: strip_ansi
  impact: removed strip_ansi is referenced in 5 other file(s): src/click/termui.py:17, src/click/_termui_impl.py:26, ...
  ! removed strip_ansi is still referenced in 5 file(s) outside this diff, e.g. src/click/termui.py:17
```

The real-commit example above run with `--repo` also reports that nothing else in click referenced the two removed helpers.

Same report as HTML: [live demo](https://mohamed-elshamy-ai.github.io/diffbrief/) (static pre-generated report, nothing runs on your machine).

## Usage

```bash
python3 diffbrief.py pr.diff              # text brief to stdout
git diff HEAD~3 | python3 diffbrief.py    # from a pipe
python3 diffbrief.py pr.diff --json       # machine-readable
python3 diffbrief.py pr.diff --html out.html
python3 diffbrief.py pr.diff --repo .      # adds impact analysis (Python)
```

Exit code `2` when the input contains no unified diff. Everything is one stdlib-only Python file (`diffbrief.py`) — copy it anywhere, or:

```bash
pip install -e .    # optional: installs a `diffbrief` command
```

## In CI

Comment a brief on every PR, or fail a build when a possible secret appears:

```yaml
- run: git diff origin/main...HEAD | python3 diffbrief.py --json > brief.json
```

## What it is not

It does not read code semantics, does not run your tests, and does not replace review. Heuristics can miss things and can flag harmless code (an obfuscated secret, a renamed function that looks add+remove). It is the first 30 seconds of a review, not the last.

## بالعربي

`diffbrief` بيحوّل أي git diff لملخص مراجعة قصير بالإنجليزي: إيه الملفات اللي اتغيّرت، إيه الدوال اللي اتضافت أو اتشالت، هل في dependencies جديدة، وهل في حاجة خطر زي سرّ متكتوب في الكود (بيتخبّى في المخرجات)، أو `print`/`console.log` متنسي، أو ملف اختبارات اتمسح. شغّال أوفلاين، من غير مفتاح API، وملف بايثون واحد بس:

```bash
git diff main...HEAD | python3 diffbrief.py
```

الأداة مش بديل للمراجعة، هي أول ٣٠ ثانية فيها.

## License

MIT — see [LICENSE](LICENSE).
