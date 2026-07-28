#!/bin/bash
# ─────────────────────────────────────────────────────
#  the user AI — Integrity Check
#  Usage: bash test.sh
#  Run anytime to verify the full project is healthy.
# ─────────────────────────────────────────────────────

cd "$(dirname "$0")"
source venv/bin/activate

GREEN='\033[0;32m'
RED='\033[0;31m'
NC='\033[0m'
PASS=0
FAIL=0

ok()   { echo -e "  ${GREEN}✓${NC} $1"; PASS=$((PASS+1)); }
fail() { echo -e "  ${RED}✗${NC} $1"; FAIL=$((FAIL+1)); }

echo ""
echo "════════════════════════════════════════════"
echo "  the user AI — Integrity Check"
echo "════════════════════════════════════════════"

# ── 1. Python dependencies ────────────────────
echo ""
echo "▶ Dependencies"
python - <<'EOF'
import importlib, sys
deps = {
    'yfinance':'yfinance', 'pandas':'pandas', 'flask':'Flask',
    'requests':'requests', 'chromadb':'chromadb', 'bs4':'beautifulsoup4',
    'dotenv':'python-dotenv', 'playwright':'playwright'
}
missing = []
for mod, pkg in deps.items():
    try:
        importlib.import_module(mod)
        print(f"  ✓ {pkg}")
    except ImportError:
        print(f"  ✗ {pkg} MISSING")
        missing.append(pkg)
if missing:
    sys.exit(1)
EOF
if [ $? -eq 0 ]; then PASS=$((PASS+1)); else FAIL=$((FAIL+1)); fi

# ── 2. Core scripts ───────────────────────────
echo ""
echo "▶ Core scripts"
python - 2>/dev/null <<'EOF'
import importlib, sys
mods = ['stock_report','buy_zones','alerts','dashboard']
for m in mods:
    try:
        importlib.import_module(m)
        print(f"  ✓ {m}")
    except Exception as e:
        print(f"  ✗ {m}: {e}")
        sys.exit(1)
EOF
if [ $? -eq 0 ]; then PASS=$((PASS+1)); else FAIL=$((FAIL+1)); fi

# ── 3. Module packages ────────────────────────
echo ""
echo "▶ Module packages"
python - 2>/dev/null <<'EOF'
import importlib, sys
packages = {
    'email_rag.ingest': 'email_rag/ingest.py',
    'email_rag.query':  'email_rag/query.py',
    'travel.duffel':    'travel/duffel.py',
    'travel.serpapi':   'travel/serpapi.py',
    'travel.search':    'travel/search.py',
    'ratings.db':         'ratings/db.py',
    'ratings.fetch':      'ratings/fetch.py',
    'ratings.query':      'ratings/query.py',
    'community.db':         'community/db.py',
    'community.fetch':      'community/fetch.py',
    'community.query':      'community/query.py',
}
ok = True
for mod, path in packages.items():
    try:
        importlib.import_module(mod)
        print(f"  ✓ {path}")
    except Exception as e:
        print(f"  ✗ {path}: {e}")
        ok = False
if not ok:
    sys.exit(1)
EOF
if [ $? -eq 0 ]; then PASS=$((PASS+1)); else FAIL=$((FAIL+1)); fi

# ── 4. Chat commands run via -m (not as scripts) ──
echo ""
echo "▶ Chat commands (subprocess -m invocation)"
python - 2>/dev/null <<'EOF'
import subprocess, sys
cmds = [
    ([sys.executable, "-m", "community.query"], "community.query"),
    ([sys.executable, "-m", "ratings.query"], "ratings.query"),
    ([sys.executable, "-m", "email_rag.query", "--help"], "email_rag.query"),
    ([sys.executable, "-m", "travel.search"], "travel.search"),
]
ok = True
for args, label in cmds:
    r = subprocess.run(args, capture_output=True, text=True)
    # exit 0 or 1 (usage) both mean the module loaded correctly
    if "ModuleNotFoundError" in r.stderr or "ImportError" in r.stderr:
        print(f"  ✗ {label}: {r.stderr.strip()[:120]}")
        ok = False
    else:
        print(f"  ✓ {label}")
if not ok:
    sys.exit(1)
EOF
if [ $? -eq 0 ]; then PASS=$((PASS+1)); else FAIL=$((FAIL+1)); fi

# ── 5. No hardcoded dev paths ─────────────────
echo ""
echo "▶ No hardcoded dev paths (/Users/youruser)"
FILES=(
    dashboard.py stock_report.py alerts.py buy_zones.py
    email_rag/ingest.py email_rag/query.py
    travel/duffel.py travel/serpapi.py travel/search.py
    ratings/login.py ratings/fetch.py ratings/db.py ratings/query.py
    community/login.py community/fetch.py community/db.py community/query.py
    com.homeai.buyzone.plist com.homeai.dashboard.plist
    com.homeai.ratings.plist com.homeai.community.plist
)
FOUND=$(grep -l "youruser" "${FILES[@]}" 2>/dev/null)
if [ -z "$FOUND" ]; then
    ok "No dev paths found"
else
    fail "Dev paths found in: $FOUND"
fi

# ── 6. Plists use /Users/user/ ──────────
echo ""
echo "▶ Plists reference /Users/user/"
for PLIST in com.homeai.buyzone.plist com.homeai.dashboard.plist \
             com.homeai.ratings.plist com.homeai.community.plist; do
    if grep -q "/Users/user/" "$PLIST" 2>/dev/null; then
        ok "$PLIST"
    else
        fail "$PLIST — missing /Users/user/ path"
    fi
done

# ── 7. install.sh syntax ──────────────────────
echo ""
echo "▶ install.sh syntax"
bash -n install.sh 2>/dev/null && ok "install.sh" || fail "install.sh has syntax errors"

# ── Result ────────────────────────────────────
echo ""
echo "════════════════════════════════════════════"
if [ $FAIL -eq 0 ]; then
    echo -e "  ${GREEN}All checks passed ($PASS)${NC}"
else
    echo -e "  ${RED}$FAIL check(s) FAILED${NC} — $PASS passed"
fi
echo "════════════════════════════════════════════"
echo ""
[ $FAIL -eq 0 ]
