#!/usr/bin/env python3
"""Report blocks of MotionCal source that match another project's source.

    python3 tools/similarity_scan.py /path/to/other/project

Three passes, over source files of every language either project uses
(.py .c .h .js .jsx .ts .tsx .rs .html .css .scss .sh .cfg .toml), comments
and blank lines skipped and whitespace ignored:
  1. exact text, runs of 3 or more consecutive lines;
  2. identifiers replaced by a placeholder (catches renamed copies), runs of
     5 or more lines;
  3. shared literals: colour values (#rrggbb) and quoted text of 24 or more
     characters that appear in both projects. This is the pass that can see
     across languages (MotionCal is Python, C and one HTML page; Wobblescope
     is Rust and TypeScript): a copied palette, message or table shows here
     even when no line of code can match.
Only runs of 120 characters or more are listed in passes 1 and 2. Short runs
of the second kind are usually ordinary shapes (import lists, field
assignments). Passes 1 and 2 cannot match code translated into another
language; nothing mechanical can, which is why docs/behaviour-spec.md says
what was taken from each project as behaviour.
"""
import os
import re
import sys

KEYWORDS = set("if else for while return int double void struct static const "
               "def class import from in not and or is None True False self "
               "break continue try except finally raise with as lambda float "
               "char unsigned long sizeof".split())
EXTS = (".py", ".c", ".h", ".js", ".jsx", ".ts", ".tsx", ".rs", ".html",
        ".css", ".scss", ".sh", ".cfg", ".toml")
SKIP = ("node_modules", "target", ".git", "__pycache__", "sim_out",
        ".pytest_cache")


def code_lines(path):
    out = []
    with open(path, errors="ignore") as f:
        for i, line in enumerate(f.read().splitlines(), 1):
            t = line.strip()
            if not t or t.startswith(("#", "//", "*", "/*", '"""', "'''")):
                continue
            n = re.sub(r"\s+", "", re.sub(r"(//|#\s).*$", "", line))
            if len(n) >= 6:
                out.append((i, n))
    return out


def files(root):
    for d, _, names in os.walk(root):
        if any(s in d for s in SKIP):
            continue
        for name in names:
            if name.endswith(EXTS):
                yield os.path.join(d, name)


def shape(line):
    return re.sub(r"[A-Za-z_][A-Za-z_0-9]*",
                  lambda m: m.group(0) if m.group(0) in KEYWORDS else "I", line)


def scan(mine, theirs, minrun, renamed):
    key = shape if renamed else (lambda x: x)
    index, bodies = {}, {}
    for p in files(theirs):
        bodies[p] = code_lines(p)
        for k, (_, n) in enumerate(bodies[p]):
            index.setdefault(key(n), []).append((p, k))
    found = []
    for p in files(mine):
        cl = code_lines(p)
        used = set()
        for a in range(len(cl)):
            if a in used:
                continue
            best, where = 0, None
            for tp, tk in index.get(key(cl[a][1]), []):
                other, run = bodies[tp], 0
                while a + run < len(cl) and tk + run < len(other) and \
                        key(cl[a + run][1]) == key(other[tk + run][1]):
                    run += 1
                if run > best:
                    best, where = run, (tp, other[tk][0])
            if best >= minrun:
                chars = sum(len(cl[a + q][1]) for q in range(best))
                found.append((best, chars, os.path.relpath(p, mine), cl[a][0],
                              os.path.relpath(where[0], theirs), where[1]))
                used.update(range(a, a + best))
    return sorted(found, reverse=True)


COLOUR = re.compile(r"#[0-9a-fA-F]{6}\b")
QUOTED = re.compile(r"""(["'`])((?:(?!\1).){24,400})\1""")
# text any two programs of this kind share and nobody wrote for them
COMMON = re.compile(r"^(https?://|\s*$|[\W\d_]+$)|system-ui|sans-serif|"
                    r"Segoe UI|xmlns|www\.w3\.org|utf-?8|application/json")


def literals(root):
    cols, texts = {}, {}
    for p in files(root):
        with open(p, errors="ignore") as f:
            body = f.read()
        rel = os.path.relpath(p, root)
        for m in COLOUR.finditer(body):
            cols.setdefault(m.group(0).lower(), rel)
        for m in QUOTED.finditer(body):
            t = re.sub(r"\s+", " ", m.group(2)).strip()
            if len(t) >= 24 and not COMMON.search(t):
                texts.setdefault(t, rel)
    return cols, texts


def shared_literals(mine, theirs):
    mc, mt = literals(mine)
    tc, tt = literals(theirs)
    cols = sorted((c, mc[c], tc[c]) for c in set(mc) & set(tc)
                  if c not in ("#ffffff", "#000000"))
    texts = sorted((t, mt[t], tt[t]) for t in set(mt) & set(tt))
    return cols, texts, len(mc), len(mt)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    mine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    theirs = sys.argv[1]
    for renamed, label, minrun in ((False, "exact text", 3),
                                   (True, "identifiers renamed", 5)):
        rows = [r for r in scan(mine, theirs, minrun, renamed) if r[1] >= 120]
        print("\n%s, runs of %d+ lines and 120+ characters: %d"
              % (label, minrun, len(rows)))
        for best, chars, mp, ml, tp, tl in rows:
            print("  %2d lines (%4d chars)  %s:%d  ~  %s:%d"
                  % (best, chars, mp, ml, tp, tl))
    cols, texts, nc, nt = shared_literals(mine, theirs)
    print("\nshared literals: %d of MotionCal's %d colour values, %d of its %d "
          "quoted texts of 24+ characters" % (len(cols), nc, len(texts), nt))
    for c, a, b in cols:
        print("  colour %s  %s  ~  %s" % (c, a, b))
    for t, a, b in texts:
        print("  text %r  %s  ~  %s" % (t[:90], a, b))


if __name__ == "__main__":
    main()
