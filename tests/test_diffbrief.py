import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import diffbrief as d

SAMPLE = """diff --git a/app.py b/app.py
index 111..222 100644
--- a/app.py
+++ b/app.py
@@ -1,5 +1,8 @@ def main():
 import os
+import json
+from decimal import Decimal
+
+def compute_total(items):
+    print("debug total")
+    return sum(items)
+
 def main():
-    run()
+    compute_total([])
+    # TODO: handle empty
diff --git a/requirements.txt b/requirements.txt
index 333..444 100644
--- a/requirements.txt
+++ b/requirements.txt
@@ -1,2 +1,3 @@
 flask==3.0.0
-requests==2.31.0
+requests==2.32.3
+pyyaml>=6.0
diff --git a/.env b/.env
new file mode 100644
index 000..555
--- /dev/null
+++ b/.env
@@ -0,0 +1,2 @@
+DATABASE_URL=postgres://localhost/db
+API_KEY="sk-1234567890abcdefgh"
diff --git a/web/app.ts b/web/app.ts
index 666..777 100644
--- a/web/app.ts
+++ b/web/app.ts
@@ -1,4 +1,6 @@
 import { a } from "./a";
+import { b } from "./b";
+export function renderList(items: string[]) {
+  console.log(items);
+}
-export function oldRender() {}
diff --git a/tests/test_old.py b/tests/test_old.py
deleted file mode 100644
index 888..999
--- a/tests/test_old.py
+++ /dev/null
@@ -1,2 +0,0 @@
-def test_old():
-    pass
"""


def analyze_sample():
    return d.analyze(d.parse_diff(SAMPLE))


def test_parse_counts_and_kinds():
    files = d.parse_diff(SAMPLE)
    assert len(files) == 5
    by = {f.path: f for f in files}
    assert by[".env"].is_new
    assert by["tests/test_old.py"].is_deleted
    assert not by["app.py"].is_new


def test_symbols_and_imports_python():
    briefs, _ = analyze_sample()
    app = next(b for b in briefs if b["path"] == "app.py")
    assert "compute_total" in app["symbols_added"]
    assert "json" in app["imports_added"]
    assert "decimal" in app["imports_added"]


def test_symbols_and_imports_js():
    briefs, _ = analyze_sample()
    ts = next(b for b in briefs if b["path"] == "web/app.ts")
    assert "renderList" in ts["symbols_added"]
    assert "oldRender" in ts["symbols_removed"]
    assert "./b" in ts["imports_added"]


def test_dependency_changes():
    briefs, _ = analyze_sample()
    req = next(b for b in briefs if b["path"] == "requirements.txt")
    assert "pyyaml" in req["deps_added"]
    assert req["deps_added"]["requests"] == "2.32.3"
    assert req["deps_removed"]["requests"] == "2.31.0"


def test_env_keys_values_hidden():
    briefs, _ = analyze_sample()
    env = next(b for b in briefs if b["path"] == ".env")
    assert "DATABASE_URL" in env["env_keys"] and "API_KEY" in env["env_keys"]
    text = d.render_text(briefs, _)
    assert "postgres://localhost" not in text


def test_secret_flag_masked():
    briefs, flags = analyze_sample()
    secrets = [f for f in flags if f[1] == "secret"]
    assert secrets, "expected a secret flag"
    text = d.render_text(briefs, flags)
    assert "sk-1234567890abcdefgh" not in text  # full secret never printed


def test_debug_and_todo_flags():
    briefs, _ = analyze_sample()
    app = next(b for b in briefs if b["path"] == "app.py")
    kinds = {k for k, _ in app["flags"]}
    assert "debug" in kinds
    assert app["notes"] == 1
    ts = next(b for b in briefs if b["path"] == "web/app.ts")
    assert any(k == "debug" for k, _ in ts["flags"])


def test_deleted_test_flag():
    briefs, _ = analyze_sample()
    t = next(b for b in briefs if b["path"] == "tests/test_old.py")
    assert t["kind"] == "deleted file"
    assert any(k == "test_deleted" for k, _ in t["flags"])


def test_risky_call_flag():
    diff = """diff --git a/x.py b/x.py
index 1..2 100644
--- a/x.py
+++ b/x.py
@@ -1,1 +1,2 @@
+os.system("rm -rf /tmp/x")
"""
    _, flags = d.analyze(d.parse_diff(diff))
    assert any(k == "risky" for _, k, _ in flags)


def test_rename():
    diff = """diff --git a/old.py b/new.py
similarity index 90%
rename from old.py
rename to new.py
index 1..2 100644
--- a/old.py
+++ b/new.py
@@ -1,1 +1,1 @@
-a = 1
+a = 2
"""
    files = d.parse_diff(diff)
    assert files[0].is_rename and files[0].old_path == "old.py"


def run_cli(args, stdin=""):
    return subprocess.run([sys.executable, str(Path(d.__file__))] + args,
                          input=stdin, capture_output=True, text=True)


def test_cli_text_and_empty():
    r = run_cli([], SAMPLE)
    assert r.returncode == 0 and "compute_total" in r.stdout
    r2 = run_cli([], "not a diff")
    assert r2.returncode == 2


def test_cli_json():
    r = run_cli(["--json"], SAMPLE)
    data = json.loads(r.stdout)
    assert len(data["files"]) == 5 and data["flags"]


def test_cli_html(tmp_path):
    out = tmp_path / "r.html"
    r = run_cli(["--html", str(out)], SAMPLE)
    assert r.returncode == 0
    body = out.read_text()
    assert "diffbrief report" in body and "compute_total" in body
    assert "sk-1234567890abcdefgh" not in body


def test_real_click_sample():
    sample = Path(__file__).resolve().parent.parent / "sample-click.diff"
    if not sample.exists():
        return
    briefs, _ = d.analyze(d.parse_diff(sample.read_text()))
    assert any("test_wrap_text_keeps_words_whole" in b["symbols_added"] for b in briefs)


SRC_NO_TEST = """diff --git a/app/billing.py b/app/billing.py
--- a/app/billing.py
+++ b/app/billing.py
@@ -1,3 +1,8 @@
+def apply_discount(price, pct):
+    return price * (1 - pct / 100)
+
+def total(items):
+    return sum(items)
"""
SRC_WITH_TEST = SRC_NO_TEST + """diff --git a/tests/test_billing.py b/tests/test_billing.py
--- a/tests/test_billing.py
+++ b/tests/test_billing.py
@@ -1,2 +1,5 @@
+def test_apply_discount():
+    assert apply_discount(100, 10) == 90
"""


def test_untested_change_flagged():
    briefs, flags = d.analyze(d.parse_diff(SRC_NO_TEST))
    assert any(k == "untested" for _, k, _ in flags)
    assert d.analyze.summary["source_files_without"] == 1


def test_matching_test_clears_flag_and_counts_tests():
    briefs, flags = d.analyze(d.parse_diff(SRC_WITH_TEST))
    assert not any(k == "untested" for _, k, _ in flags)
    assert d.analyze.summary["tests_added"] == 1
    assert briefs[0]["tests"] == ["tests/test_billing.py"]


def test_docs_only_change_not_flagged():
    text = "diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1,2 @@\n+hello\n"
    briefs, flags = d.analyze(d.parse_diff(text))
    assert not flags


def test_impact_removed_symbol_still_used(tmp_path):
    (tmp_path / "lib.py").write_text("def other():\n    return 1\n")
    (tmp_path / "app.py").write_text("from lib import helper\n\nprint(helper())\n")
    (tmp_path / "svc").mkdir()
    (tmp_path / "svc" / "run.py").write_text("import lib\nlib.helper()\n")
    diff = ("diff --git a/lib.py b/lib.py\n--- a/lib.py\n+++ b/lib.py\n@@ -1,5 +1,2 @@\n"
            "-def helper():\n-    return 2\n-\n def other():\n     return 1\n")
    briefs, flags = d.analyze(d.parse_diff(diff), str(tmp_path))
    imp = briefs[0]["impact"][0]
    assert imp["symbol"] == "helper" and imp["files"] == 2
    assert any(k == "still_used" for _, k, _ in flags)


def test_impact_removed_symbol_unused(tmp_path):
    (tmp_path / "lib.py").write_text("def other():\n    return 1\n")
    diff = ("diff --git a/lib.py b/lib.py\n--- a/lib.py\n+++ b/lib.py\n@@ -1,5 +1,2 @@\n"
            "-def helper():\n-    return 2\n-\n def other():\n     return 1\n")
    briefs, flags = d.analyze(d.parse_diff(diff), str(tmp_path))
    assert briefs[0]["impact"][0]["files"] == 0
    assert not any(k == "still_used" for _, k, _ in flags)


def test_no_repo_means_no_impact():
    briefs, _ = d.analyze(d.parse_diff(SRC_NO_TEST))
    assert "impact" not in briefs[0]


SIG_DIFF = """diff --git a/svc.py b/svc.py
--- a/svc.py
+++ b/svc.py
@@ -1,2 +1,12 @@
+import json
+import requests_pro
+from os import path
+
+def fetch(url):
+    try:
+        return call(url)
+    except Exception:
+        pass
+
+def todo_later():
+    raise NotImplementedError
"""


def test_soft_signals(tmp_path):
    (tmp_path / "svc.py").write_text("import json\nimport requests_pro\nfrom os import path\n\ndef fetch(url):\n    try:\n        return call(url)\n    except Exception:\n        pass\n")
    (tmp_path / "pyproject.toml").write_text('dependencies = ["requests"]\n')
    briefs, flags = d.analyze(d.parse_diff(SIG_DIFF), str(tmp_path))
    sig = " | ".join(briefs[0]["signals"])
    assert "broad except" in sig
    assert "placeholder" in sig
    assert "imported but never used: json" in sig
    assert "requests_pro is not stdlib" in sig
    assert all(m.startswith("signal:") for _, k, m in flags if k == "signal")


def test_signals_need_no_repo_for_basic_checks():
    briefs, _ = d.analyze(d.parse_diff(SIG_DIFF))
    sig = " | ".join(briefs[0]["signals"])
    assert "broad except" in sig and "imported but never" not in sig


def test_clean_code_has_no_signals(tmp_path):
    clean = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1,3 @@\n+def add(a, b):\n+    return a + b\n"
    (tmp_path / "a.py").write_text("def add(a, b):\n    return a + b\n")
    briefs, _ = d.analyze(d.parse_diff(clean), str(tmp_path))
    assert "signals" not in briefs[0]


def test_bad_inputs_exit_cleanly(tmp_path):
    import subprocess, sys
    p = tmp_path / "b.bin"; p.write_bytes(b"\x00\x01\xa0\xff" * 100)
    for arg in (str(p), str(tmp_path / "missing.diff")):
        r = subprocess.run([sys.executable, "diffbrief.py", arg], capture_output=True, text=True)
        assert r.returncode == 2 and "Traceback" not in r.stderr


def test_pyproject_keys_are_not_dependencies():
    import diffbrief
    d = "diff --git a/pyproject.toml b/pyproject.toml\n--- a/pyproject.toml\n+++ b/pyproject.toml\n@@ -1,3 +1,4 @@\n [project]\n+requires-python = \">=3.9\"\n+dependencies = [\n+  \"requests>=2.0\",\n"
    f = diffbrief.parse_diff(d)[0]
    a, r = diffbrief._deps(f)
    assert a == {"requests": ">=2.0"} and r == {}
