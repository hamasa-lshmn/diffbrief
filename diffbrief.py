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
    rx = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*([=<>!~]=?[\w.,*]+)?")
    def pkgs(lines):
        out = {}
        for l in lines:
            m = rx.match(l)
            if m and not l.lstrip().startswith("#") and m.group(1) not in ("import", "from"):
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
                if not name and ctx.strip(): name = ctx.strip()[:40]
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


STYLE = """body{font-family:system-ui,sans-serif;background:#0d1117;color:#e6edf3;max-width:920px;margin:0 auto;padding:32px 18px;line-height:1.6}
h1{font-size:1.5rem}h2{font-size:1.05rem;color:#7ee787;margin:26px 0 6px}.card{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:14px 18px;margin:10px 0}
.tag{display:inline-block;background:#1f6feb33;color:#58a6ff;border:1px solid #1f6feb66;border-radius:20px;padding:1px 10px;font-size:.8rem;margin:2px}
.warn{background:#f8514922;color:#ffa198;border-color:#f8514966}.add{color:#3fb950}.del{color:#f85149}.mut{color:#d29922}
.stats{display:flex;gap:14px;flex-wrap:wrap;margin:10px 0}.stat{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:10px 16px}
code{background:#21262d;border-radius:4px;padding:1px 5px;font-size:.9em}ul{margin:4px 0;padding-left:20px}.foot{color:#8b949e;font-size:.85rem;margin-top:34px}"""


def render_html(briefs, flags, source=""):
    ta = sum(b["added"] for b in briefs); tr = sum(b["removed"] for b in briefs)
    e = html_mod.escape
    cards = []
    for b in briefs:
        rows = []
        for key, label, cls in (("symbols_added", "added", "add"), ("symbols_removed", "removed", "del"), ("symbols_touched", "changed", "mut")):
            if b[key]: rows.append(f"<div><span class='{cls}'>{label}:</span> " + ", ".join(f"<code>{e(s)}</code>" for s in b[key]) + "</div>")
        if b["imports_added"]: rows.append(f"<div><span class='add'>imports added:</span> {e(', '.join(b['imports_added']))}</div>")
        if b["imports_removed"]: rows.append(f"<div><span class='del'>imports removed:</span> {e(', '.join(b['imports_removed']))}</div>")
        if b["deps_added"]: rows.append(f"<div><span class='add'>dependencies added:</span> {e(', '.join(k + ('@' + v if v else '') for k, v in b['deps_added'].items()))}</div>")
        if b["deps_removed"]: rows.append(f"<div><span class='del'>dependencies removed:</span> {e(', '.join(b['deps_removed']))}</div>")
        if b["env_keys"]: rows.append(f"<div><span class='mut'>config/env keys touched (values hidden):</span> {e(', '.join(b['env_keys']))}</div>")
        if b["notes"]: rows.append(f"<div class='mut'>{b['notes']} new TODO/FIXME note(s)</div>")
        for _, msg in b["flags"]: rows.append(f"<div class='warn tag'>! {e(msg)}</div>")
        cards.append(f"<div class='card'><b>{e(b['path'])}</b> <span class='tag'>{e(b['kind'])}</span> "
                     f"<span class='add'>+{b['added']}</span> <span class='del'>-{b['removed']}</span>{''.join(rows)}</div>")
    review = ""
    if flags:
        review = "<h2>Review first</h2><ul>" + "".join(f"<li><code>{e(p)}</code> {e(m)}</li>" for p, _, m in flags[:8]) + "</ul>"
    return f"""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>diffbrief report</title><style>{STYLE}</style></head><body>
<h1>diffbrief report</h1>
<div class=stats><div class=stat><b>{len(briefs)}</b> file(s)</div><div class=stat><span class=add>+{ta}</span> added</div><div class=stat><span class=del>-{tr}</span> removed</div></div>
{f'<p>Source: <code>{e(source)}</code></p>' if source else ''}
{review}
<h2>Files</h2>
{''.join(cards)}
<p class=foot>Generated by diffbrief - deterministic heuristic summary, no LLM. It reads structure, not intent. Review the code before you trust it.</p>
</body></html>"""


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
    if pos:
        text = open(pos[0]).read()
        source = pos[0]
    else:
        text = sys.stdin.read()
        source = "stdin"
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
    sys.exit(main(sys.argv))


if __name__ == "__main__":
    cli()
