"""diffbrief - turn a git diff into a short human review brief. Deterministic, offline, no API key."""
import re, sys, os, ast, json, html as html_mod
from collections import OrderedDict

LANG_BY_EXT = {".py": "python", ".js": "js", ".jsx": "js", ".ts": "js", ".tsx": "js", ".mjs": "js"}
SYMBOL_RE = {
    "python": re.compile(r"^\s*(?:async\s+def|def|class)\s+([A-Za-z_][\w]*)"),
    "js": re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?\s+([A-Za-z_$][\w$]*)|class\s+([A-Za-z_$][\w$]*)|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>)"),
}
IMPORT_RE = {
    "python": re.compile(r"^\s*(?:from\s+([\w.]+)\s+)?import\s+(.+)"),
    "js": re.compile(r"^\s*import\b.*?from\s+['\"]([^'\"]+)['\"]|require\(['\"]([^'\"]+)['\"]\)"),
}
SECRET_RE = re.compile(
    r"(AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?:api[_-]?key|secret|token|password|passwd|pwd)\s*[:=]\s*['\"][^'\"]{12,}['\"])", re.IGNORECASE)
DEBUG_RE = {"python": re.compile(r"^\s*(?:print\(|breakpoint\(\)|pdb\.set_trace)"),
            "js": re.compile(r"\bconsole\.(log|debug|warn|error)\(")}
RISKY_RE = re.compile(r"\b(eval\(|exec\(|os\.system|subprocess\.|innerHTML\s*=|dangerouslySetInnerHTML|chmod\s+777)")
NOTE_RE = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")
DEP_FILES = {"package.json", "requirements.txt", "requirements-dev.txt", "pyproject.toml", "Pipfile", "go.mod", "Cargo.toml"}
CONFIG_RE = re.compile(r"(^|/)(\.env[\w.]*|config\.(json|ya?ml|toml|ini)|settings\.(json|ya?ml|toml|ini)|[\w.-]+\.(ya?ml|toml|ini|env))$")
TEST_RE = re.compile(r"(^|/)(test_|tests?/|__tests__/|spec/)|(_test|\.test|\.spec)\.")


class FileDiff:
    def __init__(self, old_path, path):
        self.old_path, self.path = old_path, path
        self.is_new = self.is_deleted = self.is_rename = False
        self.hunks = []  # (header_context, [(kind, text)]) kind in +-space

    @property
    def added(self): return [t for h in self.hunks for k, t in h[1] if k == "+"]
    @property
    def removed(self): return [t for h in self.hunks for k, t in h[1] if k == "-"]


def parse_diff(text):
    """Parse a unified diff into FileDiff objects."""
    files, cur, hunk = [], None, None
    for line in text.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.+) b/(.+)", line)
            cur = FileDiff(m.group(1), m.group(2)); files.append(cur); hunk = None
        elif cur is None:
            continue
        elif line.startswith("rename from "):
            cur.old_path = line[12:].strip(); cur.is_rename = True
        elif line.startswith("new file mode"):
            cur.is_new = True
        elif line.startswith("deleted file mode"):
            cur.is_deleted = True
        elif line.startswith("@@"):
            m = re.match(r"@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@\s?(.*)", line)
            hunk = (m.group(1).strip() if m else "", []); cur.hunks.append(hunk)
        elif hunk is not None and line[:1] in ("+", "-", " "):
            hunk[1].append((line[0], line[1:]))
    return files


def _symbols(lines, lang):
    rx = SYMBOL_RE.get(lang)
    if not rx: return []
    out = []
    for t in lines:
        m = rx.match(t)
        if m:
            name = next((g for g in m.groups() if g), None)
            if name: out.append(name)
    return out


def _imports(lines, lang):
    rx = IMPORT_RE.get(lang)
    if not rx: return []
    out = []
    for t in lines:
        m = rx.match(t)
        if m: out.append(next((g for g in m.groups() if g), ""))
    return out


def _mask(line):
    m = SECRET_RE.search(line)
    if not m: return None
    s = m.group(0)
    return s[:6] + "*" * 6 + s[-2:] if len(s) > 12 else s[:3] + "****"


def _deps(fd):
    """Dependency add/remove from manifest files."""
    if fd.path.endswith("package.json"):
        rx = re.compile(r'"([\w@./-]+)"\s*:\s*"([^"]+)"')
        return ({m.group(1): m.group(2) for l in fd.added if (m := rx.search(l))},
                {m.group(1): m.group(2) for l in fd.removed if (m := rx.search(l))})
    if fd.path.endswith("pyproject.toml"):
        # only quoted requirement strings such as "requests>=2.0", not table keys like requires-python
        prx = re.compile(r"""^\s*['"]([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\[[^\]]*\])?\s*([<>=!~][^'";]*)?(?:;[^'"]*)?['"]\s*,?\s*$""")
        def ppk(lines):
            out = {}
            for l in lines:
                m = prx.match(l)
                if m: out[m.group(1)] = (m.group(2) or "").strip().lstrip("=")
            return out
        return ppk(fd.added), ppk(fd.removed)
    rx = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*([=<>!~]=?[\w.,*]+)?")
    NOT_DEP = {"name", "version", "edition", "authors", "description", "license", "readme", "module", "go", "require", "replace", "exclude", "include", "keywords", "repository", "homepage"}
    def pkgs(lines):
        out = {}
        for l in lines:
            m = rx.match(l)
            if m and not l.lstrip().startswith("#") and m.group(1) not in ("import", "from") and m.group(1) not in NOT_DEP and not l.lstrip().startswith("["):
                out[m.group(1)] = (m.group(2) or "").lstrip("=")
        return out
    return pkgs(fd.added), pkgs(fd.removed)


TEST_FUNC_RE = {"python": re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)"),
                "js": re.compile(r"^\s*(?:it|test)(?:\.\w+)?\(\s*['\"`]([^'\"`]+)")}
CODE_EXT = set(LANG_BY_EXT) | {".go", ".rs", ".java", ".rb", ".php", ".c", ".cc", ".cpp", ".cs", ".swift", ".kt"}


def _stem(path):
    base = path.rsplit("/", 1)[-1]
    stem = base.rsplit(".", 1)[0]
    for pre in ("test_",):
        if stem.startswith(pre): stem = stem[len(pre):]
    for suf in ("_test", ".test", ".spec"):
        if stem.endswith(suf): stem = stem[: -len(suf)]
    return stem.lower()


def _test_awareness(files, briefs):
    """Diff-only test awareness. For every changed source file, look for a changed test
    that matches by file name or mentions one of its changed symbols. Returns (summary, flags)."""
    tests = [fd for fd in files if TEST_RE.search(fd.path) and not fd.is_deleted]
    test_stems = {fd.path: _stem(fd.path) for fd in tests}
    test_text = {fd.path: "\n".join(fd.added + fd.removed) for fd in tests}
    new_tests, flags = 0, []
    for fd in tests:
        base = fd.path.rsplit("/", 1)[-1]
        lang = LANG_BY_EXT.get("." + base.rsplit(".", 1)[-1] if "." in base else "")
        rx = TEST_FUNC_RE.get(lang)
        if rx:
            added = {m.group(1) for l in fd.added if (m := rx.match(l))}
            removed = {m.group(1) for l in fd.removed if (m := rx.match(l))}
            new_tests += len(added - removed)
    untested, covered = [], []
    for fd, b in zip(files, briefs):
        base = fd.path.rsplit("/", 1)[-1]
        ext = "." + base.rsplit(".", 1)[-1] if "." in base else ""
        if ext not in CODE_EXT or TEST_RE.search(fd.path) or fd.is_deleted:
            continue
        names = set(b["symbols_added"]) | set(b["symbols_removed"]) | {t for t in b["symbols_touched"] if re.fullmatch(r"[A-Za-z_$][\w$]*", t)}
        logic = bool(names) or b["added"] + b["removed"] >= 10
        if not logic:
            continue
        stem = _stem(fd.path)
        hit = [p for p, st in test_stems.items() if stem and (st == stem or stem in st or st in stem and len(st) > 3)]
        hit += [p for p, t in test_text.items() if p not in hit and any(re.search(r"\b" + re.escape(n) + r"\b", t) for n in names | {stem} if len(n) > 2)]
        b["tests"] = hit[:4]
        if hit:
            covered.append(fd.path)
        else:
            untested.append(fd.path)
            b["flags"].append(("untested", "logic changed, no matching test change in this diff"))
    summary = {"tests_added": new_tests, "test_files_changed": len(tests),
               "source_files_with_test_change": len(covered), "source_files_without": len(untested)}
    return summary, untested


SKIP_DIRS = {".git", "node_modules", "venv", ".venv", "env", "__pycache__", "build", "dist", ".tox", "site-packages"}
COMMON_NAMES = {"run", "main", "get", "set", "add", "update", "load", "save", "close", "open", "read", "write", "name", "data",
                "init", "start", "stop", "parse", "build", "test", "setup", "handle", "process", "result", "value"}


def _py_files(repo, limit=3000):
    n = 0
    for root, dirs, names in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.endswith(".egg-info")]
        for nm in names:
            if nm.endswith(".py"):
                n += 1
                if n > limit: return
                yield os.path.join(root, nm)


def _refs_in_file(path, wanted):
    """Name-based references (calls, attribute uses, imports) to wanted names in one Python file."""
    try:
        if os.path.getsize(path) > 1_000_000: return {}
        tree = ast.parse(open(path, encoding="utf-8", errors="replace").read())
    except (SyntaxError, OSError, ValueError):
        return {}
    hits = {}
    for node in ast.walk(tree):
        name = None
        if isinstance(node, ast.Name): name = node.id
        elif isinstance(node, ast.Attribute): name = node.attr
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name in wanted: hits.setdefault(a.name, []).append(node.lineno)
            continue
        if name in wanted:
            hits.setdefault(name, []).append(node.lineno)
    return hits


def _impact(files, briefs, repo):
    """For Python symbols removed or changed, list references in repo files that are NOT part of this diff.
    Name-based (no type resolution): it can over-match common names and misses dynamic use."""
    repo = os.path.abspath(repo)
    in_diff = {os.path.normpath(os.path.join(repo, fd.path)) for fd in files}
    wanted = {}
    for fd, b in zip(files, briefs):
        if not fd.path.endswith(".py") or fd.is_new: continue
        for n in b["symbols_removed"]:
            if not n.startswith("test_"): wanted.setdefault(n, []).append((fd.path, "removed"))
        for n in b["symbols_touched"]:
            if re.fullmatch(r"[A-Za-z_]\w*", n) and not n.startswith("test_"): wanted.setdefault(n, []).append((fd.path, "changed"))
    wanted = {n: v for n, v in wanted.items() if not n.startswith("__")}
    if not wanted: return
    found = {n: [] for n in wanted}
    for p in _py_files(repo):
        if os.path.normpath(p) in in_diff: continue
        for n, lines in _refs_in_file(p, set(wanted)).items():
            found[n].append((os.path.relpath(p, repo), lines[0], len(lines)))
    for fd, b in zip(files, briefs):
        imp = []
        for n, srcs in wanted.items():
            for path, how in srcs:
                if path != fd.path: continue
                refs = found[n]
                if not refs: 
                    if how == "removed": imp.append({"symbol": n, "how": how, "refs": [], "files": 0})
                    continue
                imp.append({"symbol": n, "how": how, "files": len(refs), "common_name": n in COMMON_NAMES,
                            "refs": [f"{r}:{ln}" for r, ln, _ in refs[:4]]})
        if imp:
            b["impact"] = imp
            for i in imp:
                if i["how"] == "removed" and i["files"] and not i.get("common_name"):
                    b["flags"].append(("still_used", f"removed {i['symbol']} is still referenced in {i['files']} file(s) outside this diff, e.g. {i['refs'][0]}"))


PLACEHOLDER_RE = re.compile(r"NotImplementedError|your code here|implementation goes here|placeholder|TODO: implement|rest of (the )?(code|file|function)|\.\.\. ?existing", re.IGNORECASE)
PIP_ALIASES = {"yaml": "pyyaml", "pil": "pillow", "cv2": "opencv-python", "sklearn": "scikit-learn", "bs4": "beautifulsoup4",
               "dateutil": "python-dateutil", "dotenv": "python-dotenv", "docx": "python-docx", "pptx": "python-pptx",
               "fitz": "pymupdf", "jwt": "pyjwt", "serial": "pyserial", "attr": "attrs", "google": "google"}


def _declared_deps(repo, files):
    names = set()
    for fd in files:
        if fd.path.rsplit("/", 1)[-1] in DEP_FILES:
            for l in fd.added + [t for h in fd.hunks for k, t in h[1] if k == " "]:
                names |= {w.lower().replace("_", "-") for w in re.findall(r"[A-Za-z][\w.-]+", l)}
    if repo:
        for nm in DEP_FILES:
            p = os.path.join(repo, nm)
            if os.path.isfile(p):
                names |= {w.lower().replace("_", "-") for w in re.findall(r"[A-Za-z][\w.-]+", open(p, errors="replace").read())}
    return names


def _local_modules(repo, files):
    mods = {fd.path.split("/")[0].rsplit(".", 1)[0] for fd in files}
    if repo:
        for e in os.listdir(repo):
            mods.add(e.rsplit(".", 1)[0])
        for sub in ("src", "lib"):
            d = os.path.join(repo, sub)
            if os.path.isdir(d):
                mods |= {e.rsplit(".", 1)[0] for e in os.listdir(d)}
    return mods


def _signals(files, briefs, repo):
    """Soft review signals that often show up in fast, assistant-written changes. These are quality
    signals only. They say nothing about who or what wrote the code."""
    stdlib = getattr(sys, "stdlib_module_names", set())
    declared = _declared_deps(repo, files) if repo else None
    local = _local_modules(repo, files) if repo else None
    for fd, b in zip(files, briefs):
        if fd.is_deleted or TEST_RE.search(fd.path): continue
        base = fd.path.rsplit("/", 1)[-1]
        lang = LANG_BY_EXT.get("." + base.rsplit(".", 1)[-1] if "." in base else "")
        if not lang: continue
        sig = []
        lines = [t for h in fd.hunks for k, t in h[1] if k in "+ "]
        added = fd.added
        # broad except that swallows the error
        for h in fd.hunks:
            body = h[1]
            for i, (k, t) in enumerate(body):
                if k == "+" and lang == "python" and re.match(r"\s*except(\s+(Exception|BaseException))?\s*:", t):
                    nxt = next((x for kk, x in body[i + 1:i + 3] if x.strip()), "")
                    if re.match(r"\s*(pass|continue|\.\.\.)\s*$", nxt):
                        sig.append("broad except that swallows the error"); break
                if k == "+" and lang == "js" and re.match(r"\s*catch\s*(\(\w*\))?\s*\{\s*\}", t):
                    sig.append("empty catch block"); break
        if any(PLACEHOLDER_RE.search(l) for l in added):
            sig.append("placeholder or unfinished code added")
        code = [l for l in added if l.strip()]
        comments = [l for l in code if l.lstrip().startswith(("#", "//", "/*", "*"))]
        if len(code) >= 30 and len(comments) / len(code) >= 0.4:
            sig.append(f"comment-heavy addition ({len(comments)} of {len(code)} added lines are comments)")
        if lang == "python" and repo:
            full = None
            p = os.path.join(repo, fd.path)
            if os.path.isfile(p) and os.path.getsize(p) < 1_000_000:
                full = open(p, errors="replace").read()
            added_imports = [m for l in added if (m := IMPORT_RE["python"].match(l))]
            for m in added_imports:
                mod = (m.group(1) or "").split(".")[0] if m.group(1) else ""
                names = [n.strip().split(" as ")[-1].strip() for n in m.group(2).split(",")]
                if not m.group(1):
                    mod = m.group(2).split(",")[0].split(" as ")[0].strip().split(".")[0]
                if full:
                    for n in names:
                        n0 = n.split(".")[0]
                        if n0.isidentifier() and len(re.findall(r"\b" + re.escape(n0) + r"\b", full)) < 2:
                            sig.append(f"imported but never used: {n0}")
                if mod and mod.isidentifier() and mod not in stdlib and mod not in local and not (m.group(1) or "").startswith("."):
                    pipn = PIP_ALIASES.get(mod.lower(), mod.lower()).replace("_", "-")
                    if declared is not None and pipn not in declared and mod.lower().replace("_", "-") not in declared:
                        sig.append(f"import {mod} is not stdlib, not in the repo and not in any dependency file")
        if sig:
            b["signals"] = sorted(set(sig))[:8]
            for x in b["signals"]:
                b["flags"].append(("signal", "signal: " + x))


FLAG_ORDER = {"secret": 0, "still_used": 1, "test_deleted": 1, "risky": 2, "untested": 3, "signal": 4, "debug": 5}


def analyze(files, repo=None):
    """Turn FileDiffs into a brief: per-file summary + risk flags."""
    briefs, flags = [], []
    for fd in files:
        base = fd.path.rsplit("/", 1)[-1]
        ext = "." + base.rsplit(".", 1)[-1] if "." in base else ""
        lang = LANG_BY_EXT.get(ext)
        b = OrderedDict(path=fd.path, kind="modified", added=len(fd.added), removed=len(fd.removed),
                        symbols_added=[], symbols_removed=[], symbols_touched=[], imports_added=[],
                        imports_removed=[], deps_added={}, deps_removed={}, env_keys=[], notes=0, flags=[])
        if fd.is_new: b["kind"] = "new file"
        if fd.is_deleted: b["kind"] = "deleted file"
        if fd.is_rename: b["kind"] = f"renamed from {fd.old_path}"
        if lang:
            b["symbols_added"] = sorted(set(_symbols(fd.added, lang)) - set(_symbols(fd.removed, lang)))
            b["symbols_removed"] = sorted(set(_symbols(fd.removed, lang)) - set(_symbols(fd.added, lang)))
            known = set(b["symbols_added"]) | set(b["symbols_removed"])
            touched = []
            for ctx, lines in fd.hunks:
                name = None
                if lang in SYMBOL_RE:
                    m = SYMBOL_RE[lang].match(ctx)
                    if m: name = next((g for g in m.groups() if g), None)
                if not name and ctx.strip():
                    c = ctx.strip()
                    if not re.match(r"(from|import|#include|use|require)\b", c):
                        name = c if len(c) <= 40 else c[:40].rsplit(" ", 1)[0] + "…"
                if name and name not in known and any(k in "+-" for k, _ in lines):
                    touched.append(name); known.add(name)
            b["symbols_touched"] = touched[:8]
            b["imports_added"] = sorted(set(_imports(fd.added, lang)) - set(_imports(fd.removed, lang)))[:10]
            b["imports_removed"] = sorted(set(_imports(fd.removed, lang)) - set(_imports(fd.added, lang)))[:10]
        if base in DEP_FILES:
            b["deps_added"], b["deps_removed"] = _deps(fd)
        if CONFIG_RE.search(fd.path):
            rx = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][\w.-]*)\s*[:=]")
            b["env_keys"] = sorted({m.group(1) for l in fd.added if (m := rx.match(l))})[:15]
        for l in fd.added:
            masked = _mask(l)
            if masked:
                b["flags"].append(("secret", f"possible secret added (masked: {masked})")); continue
            if lang and DEBUG_RE[lang].search(l):
                b["flags"].append(("debug", "debug statement added: " + l.strip()[:50]))
            if RISKY_RE.search(l):
                b["flags"].append(("risky", "risky call added: " + l.strip()[:50]))
            if NOTE_RE.search(l):
                b["notes"] += 1
        if fd.is_deleted and TEST_RE.search(fd.path):
            b["flags"].append(("test_deleted", "test file deleted"))
        briefs.append(b)
    summary, _ = _test_awareness(files, briefs)
    _signals(files, briefs, repo if repo and os.path.isdir(repo) else None)
    if repo and os.path.isdir(repo):
        _impact(files, briefs, repo)
        summary["impact_checked"] = True
    for b in briefs:
        b["flags"] = b["flags"][:10]
        for kind, msg in b["flags"]:
            flags.append((b["path"], kind, msg))
    flags.sort(key=lambda f: FLAG_ORDER.get(f[1], 9))
    analyze.summary = summary
    return briefs, flags


def render_text(briefs, flags):
    ta = sum(b["added"] for b in briefs); tr = sum(b["removed"] for b in briefs)
    out = [f"diffbrief: {len(briefs)} file(s), +{ta} -{tr}"]
    sm = getattr(analyze, "summary", None)
    if sm:
        out.append(f"tests: {sm['tests_added']} new test(s) in {sm['test_files_changed']} test file(s); "
                   f"{sm['source_files_with_test_change']} source file(s) with a matching test change, "
                   f"{sm['source_files_without']} without")
    out.append("")
    for b in briefs:
        out.append(f"* {b['path']} ({b['kind']}, +{b['added']} -{b['removed']})")
        for key, label in (("symbols_added", "added"), ("symbols_removed", "removed"), ("symbols_touched", "changed")):
            if b[key]: out.append(f"  {label}: {', '.join(b[key])}")
        if b["imports_added"]: out.append(f"  imports added: {', '.join(b['imports_added'])}")
        if b["imports_removed"]: out.append(f"  imports removed: {', '.join(b['imports_removed'])}")
        if b["deps_added"]: out.append(f"  dependencies added: {', '.join(k + ('@' + v if v else '') for k, v in b['deps_added'].items())}")
        if b["deps_removed"]: out.append(f"  dependencies removed: {', '.join(b['deps_removed'])}")
        if b["env_keys"]: out.append(f"  config/env keys touched (values hidden): {', '.join(b['env_keys'])}")
        if b["notes"]: out.append(f"  {b['notes']} new TODO/FIXME note(s)")
        for i in b.get("impact", []):
            if i["files"]:
                note = " (common name, may over-match)" if i.get("common_name") else ""
                out.append(f"  impact: {i['how']} {i['symbol']} is referenced in {i['files']} other file(s): {', '.join(i['refs'])}{note}")
            else:
                out.append(f"  impact: removed {i['symbol']} has no references in the rest of the repo")
        if b.get("tests"): out.append(f"  matching test change: {', '.join(b['tests'])}")
        for _, msg in b["flags"]: out.append(f"  ! {msg}")
        out.append("")
    if flags:
        out.append("Review first: " + "; ".join(f"{p} ({m})" for p, _, m in flags[:5]))
    return "\n".join(out).rstrip() + "\n"


STYLE = """
:root{--paper:#f3efe4;--card:#fbf8f0;--ink:#1c1b18;--mut:#5b574c;--line:#d8d1bf;--pencil:#c8341b;--hl:#f5d547;--ok:#2e6b3b;
--serif:'Instrument Serif',Georgia,'Times New Roman',serif;--mono:'DM Mono',ui-monospace,SFMono-Regular,Menlo,monospace;--sans:'Figtree',system-ui,sans-serif;
--ease:cubic-bezier(.16,1,.3,1);--spring:cubic-bezier(.22,1.36,.32,1)}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:400 1rem/1.6 var(--sans);-webkit-font-smoothing:antialiased}
.sheet{max-width:960px;margin-inline:auto;padding:40px 22px 60px}
.kicker{font:500 .78rem/1 var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--mut)}
h1{font:400 clamp(2.6rem,9vw,4.6rem)/.98 var(--serif);margin:.4rem 0 .2rem;letter-spacing:-.015em}
h1 em{font-style:italic;color:var(--pencil)}
.src{font:400 .85rem var(--mono);color:var(--mut);margin:0 0 22px}
.ledger{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));border:2px solid var(--ink);margin:18px 0 30px;background:var(--card)}
.ledger div{padding:12px 16px;border-inline-end:1px solid var(--line)}
.ledger div:last-child{border-inline-end:0}
.ledger b{display:block;font:400 2rem/1.1 var(--serif)}
.ledger span{font:500 .72rem var(--mono);letter-spacing:.1em;text-transform:uppercase;color:var(--mut)}
.add{color:var(--ok)}.del{color:var(--pencil)}
h2{font:400 1.7rem/1.1 var(--serif);margin:34px 0 12px;display:flex;align-items:baseline;gap:12px}
h2:after{content:"";flex:1;border-bottom:1px solid var(--ink);transform:translateY(-.35em)}
.first{counter-reset:n;list-style:none;margin:0;padding:0;border:2px solid var(--pencil);background:var(--card)}
.first li{counter-increment:n;display:grid;grid-template-columns:2.4rem 1fr;gap:6px;padding:12px 16px;border-bottom:1px dashed var(--line)}
.first li:last-child{border-bottom:0}
.first li:before{content:counter(n);font:400 1.6rem/1 var(--serif);color:var(--pencil)}
.first code{font:500 .86rem var(--mono)}
.first .why{display:block;color:var(--mut);font-size:.92rem}
.clear{border:2px solid var(--ok);background:var(--card);padding:12px 16px;color:var(--ok);font-weight:600}
.file{background:var(--card);border:1px solid var(--ink);margin:14px 0;display:grid;grid-template-columns:minmax(0,1fr);transition:transform .25s var(--ease),box-shadow .25s var(--ease)}
.file:hover{transform:translate(-2px,-2px);box-shadow:4px 4px 0 var(--ink)}
.file>header{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:baseline;padding:10px 16px;border-bottom:1px solid var(--ink);background:var(--paper)}
.file .path{font:500 .92rem var(--mono);overflow-wrap:anywhere}
.stamp{font:500 .68rem var(--mono);letter-spacing:.1em;text-transform:uppercase;border:1px solid var(--ink);padding:2px 7px}
.file .nums{margin-inline-start:auto;font:500 .85rem var(--mono)}
.rows{padding:10px 16px 14px;display:grid;gap:7px}
.row{display:grid;grid-template-columns:8.5rem 1fr;gap:10px;font-size:.93rem}
.row>span{min-width:0;overflow-wrap:anywhere}.row>span:first-child{font:500 .74rem var(--mono);letter-spacing:.08em;text-transform:uppercase;color:var(--mut);padding-top:3px}
.chip{display:inline-block;max-width:100%;overflow-wrap:anywhere;font:400 .84rem var(--mono);background:var(--paper);border:1px solid var(--line);padding:0 7px;margin:2px 4px 2px 0}
.chip.a:before{content:"+ ";color:var(--ok)}.chip.r:before{content:"\u2212 ";color:var(--pencil)}.chip.c:before{content:"~ ";color:var(--mut)}
.note{font-weight:500;background:linear-gradient(transparent 62%,rgba(245,213,71,.7) 62%);padding:0 2px}
.red{color:var(--pencil);font-weight:600;text-decoration:underline wavy var(--pencil) 1px;text-underline-offset:4px}
.sig{color:var(--mut);font-style:italic}
.foot{margin-top:40px;padding-top:14px;border-top:2px solid var(--ink);font:400 .85rem var(--mono);color:var(--mut)}
@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
.sheet>*{animation:rise .7s var(--ease) both}
.sheet>*:nth-child(2){animation-delay:.06s}.sheet>*:nth-child(3){animation-delay:.12s}.sheet>*:nth-child(4){animation-delay:.18s}.sheet>*:nth-child(5){animation-delay:.24s}.sheet>*:nth-child(n+6){animation-delay:.3s}
:focus-visible{outline:3px solid var(--ink);outline-offset:3px}
@media (max-width:560px){.row{grid-template-columns:minmax(0,1fr);gap:2px}.sheet{padding-inline:16px}.ledger div{border-inline-end:0;border-bottom:1px solid var(--line)}}
@media (prefers-reduced-motion:reduce){*,*:before,*:after{animation:none!important;transition:none!important}}
"""


def render_html(briefs, flags, source=""):
    ta = sum(b["added"] for b in briefs); tr = sum(b["removed"] for b in briefs)
    e = html_mod.escape
    sm = getattr(analyze, "summary", {}) or {}
    cards = []
    for b in briefs:
        rows = []
        def row(label, inner): rows.append(f"<div class='row'><span>{label}</span><span>{inner}</span></div>")
        for key, label, cls in (("symbols_added", "added", "a"), ("symbols_removed", "removed", "r"), ("symbols_touched", "changed", "c")):
            if b[key]: row(label, "".join(f"<span class='chip {cls}'>{e(x)}</span>" for x in b[key]))
        if b["imports_added"]: row("imports +", e(", ".join(b["imports_added"])))
        if b["imports_removed"]: row("imports \u2212", e(", ".join(b["imports_removed"])))
        if b["deps_added"]: row("deps added", e(", ".join(k + ("@" + v if v else "") for k, v in b["deps_added"].items())))
        if b["deps_removed"]: row("deps removed", e(", ".join(b["deps_removed"])))
        if b["env_keys"]: row("config keys", e(", ".join(b["env_keys"])) + " <span class='sig'>(values hidden)</span>")
        if b["notes"]: row("notes", f"{b['notes']} new TODO/FIXME")
        if b.get("tests"): row("tests", "<span class='chip'>" + "</span><span class='chip'>".join(e(t) for t in b["tests"]) + "</span>")
        for i in b.get("impact", []):
            if i["files"]:
                more = " <span class='sig'>(common name, may over-match)</span>" if i.get("common_name") else ""
                row("impact", f"{e(i['how'])} <b>{e(i['symbol'])}</b> still referenced in {i['files']} other file(s): " + e(", ".join(i["refs"])) + more)
            else:
                row("impact", f"removed <b>{e(i['symbol'])}</b>: no references in the rest of the repo")
        for kind, msg in b["flags"]:
            if kind == "signal": row("signal", f"<span class='sig'>{e(msg[8:])}</span>")
            elif kind == "untested": row("tests", f"<span class='note'>{e(msg)}</span>")
            else: row("flag", f"<span class='red'>{e(msg)}</span>")
        body = f"<div class='rows'>{''.join(rows)}</div>" if rows else ""
        cards.append(f"<article class='file'><header><span class='path'>{e(b['path'])}</span> <span class='stamp'>{e(b['kind'])}</span>"
                     f"<span class='nums'><span class='add'>+{b['added']}</span> <span class='del'>\u2212{b['removed']}</span></span></header>{body}</article>")
    if flags:
        items = "".join(f"<li><code>{e(p)}</code><span class='why'>{e(m[8:] if m.startswith('signal: ') else m)}</span></li>" for p, _, m in flags[:8])
        review = f"<h2>Look at first</h2><ol class='first'>{items}</ol>"
    else:
        review = "<h2>Look at first</h2><div class='clear'>Nothing flagged. That is not a clean bill of health, only that none of the checks fired.</div>"
    tests = ""
    if sm:
        tests = (f"<div><b>{sm.get('tests_added', 0)}</b><span>new tests</span></div>"
                 f"<div><b>{sm.get('source_files_without', 0)}</b><span>source files without a test change</span></div>")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>diffbrief report</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=DM+Mono:wght@400;500&family=Figtree:wght@400;500;600&display=swap" rel="stylesheet">
<style>{STYLE}</style></head><body><main class="sheet">
<div class="kicker">diffbrief / review brief</div>
<h1>What changed, and <em>what first?</em></h1>
{f'<p class="src">source: {e(source)}</p>' if source else ''}
<div class="ledger"><div><b>{len(briefs)}</b><span>files</span></div><div><b class="add">+{ta}</b><span>added</span></div><div><b class="del">\u2212{tr}</b><span>removed</span></div>{tests}</div>
{review}
<h2>Files</h2>
{''.join(cards)}
<p class="foot">Generated by diffbrief. Deterministic heuristics, no LLM. It reads the structure of the diff, not the intent of the code. Signals are review hints, not findings.</p>
</main></body></html>"""


def brief_text(diff_text, source=""):
    files = parse_diff(diff_text)
    briefs, flags = analyze(files)
    return render_text(briefs, flags)


def main(argv):
    pos, opts = [], {}
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--html":
            opts["html"] = True
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                opts["html_out"] = argv[i + 1]; i += 1
        elif a.startswith("--html="):
            opts["html"] = True; opts["html_out"] = a.split("=", 1)[1]
        elif a == "--repo":
            opts["repo"] = argv[i + 1]; i += 1
        elif a.startswith("--repo="):
            opts["repo"] = a.split("=", 1)[1]
        elif a == "--json":
            opts["json"] = True
        elif a in ("-h", "--help"):
            print(__doc__ or ""); print("usage: diffbrief.py [input.diff] [--json] [--html [out.html]] [--repo DIR]  (reads stdin when no input file)")
            return 0
        else:
            pos.append(a)
        i += 1
    try:
        if pos:
            with open(pos[0], "rb") as fh: raw = fh.read()
            source = pos[0]
        else:
            raw = sys.stdin.buffer.read()
            source = "stdin"
    except OSError as e:
        print(f"diffbrief: cannot read {pos[0] if pos else 'input'}: {e.strerror or e}", file=sys.stderr); return 2
    if b"\0" in raw[:4096]:
        print("diffbrief: input looks like a binary file, not a text diff", file=sys.stderr); return 2
    text = raw.decode("utf-8", errors="replace")
    files = parse_diff(text)
    if not files:
        print("diffbrief: no unified diff found on input", file=sys.stderr); return 2
    repo = opts.get("repo") or ("." if os.path.isdir(".git") else None)
    briefs, flags = analyze(files, repo)
    if "json" in opts:
        print(json.dumps({"files": briefs, "summary": getattr(analyze, "summary", {}), "flags": [{"path": p, "kind": k, "msg": m} for p, k, m in flags]}, indent=2)); return 0
    if "html" in opts:
        out = opts.get("html_out", "diffbrief-report.html")
        open(out, "w").write(render_html(briefs, flags, source))
        print(f"wrote {out}"); return 0
    print(render_text(briefs, flags), end="")
    return 0


def cli():
    try:
        sys.exit(main(sys.argv))
    except BrokenPipeError:
        try: os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except Exception: pass
        sys.exit(0)


if __name__ == "__main__":
    cli()
