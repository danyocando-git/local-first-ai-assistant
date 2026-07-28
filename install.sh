#!/bin/bash
set -e

# ─────────────────────────────────────────────
#  the user AI — Mac Mini M4 Install Script
#  Run once after cloning the repo.
#  Usage: bash install.sh
# ─────────────────────────────────────────────

INSTALL_DIR="$HOME/home-ai"
LAUNCH_AGENTS="$HOME/Library/LaunchAgents"

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m'

ok()   { echo -e "${GREEN}✓${NC} $1"; }
warn() { echo -e "${YELLOW}!${NC} $1"; }
fail() { echo -e "${RED}✗ ERROR:${NC} $1"; exit 1; }
step() { echo -e "\n${YELLOW}▶ $1${NC}"; }

echo ""
echo "════════════════════════════════════════"
echo "  the user AI — Install"
echo "════════════════════════════════════════"

# ── 1. Check we're in the right place ────────
step "Checking install directory"
if [ "$PWD" != "$INSTALL_DIR" ]; then
    fail "Run this script from $INSTALL_DIR\n  cd ~/home-ai && bash install.sh"
fi
ok "Directory: $INSTALL_DIR"

# ── 2. Check Python ───────────────────────────
step "Checking Python"
if ! command -v python3 &>/dev/null; then
    fail "python3 not found. Install from https://www.python.org/downloads/"
fi
PYTHON_VER=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
ok "Python $PYTHON_VER found"

# ── 3. Check Homebrew tools ───────────────────
step "Checking system tools"
if ! command -v brew &>/dev/null; then
    warn "Homebrew not found — install from https://brew.sh (needed for libpst)"
else
    ok "Homebrew found"
    if ! command -v readpst &>/dev/null; then
        warn "readpst not found — installing libpst (needed for email .pst ingestion)..."
        brew install libpst
        ok "libpst installed (readpst available)"
    else
        ok "readpst found"
    fi
fi

# ── 4. Check Ollama ───────────────────────────
step "Checking Ollama"
if ! command -v ollama &>/dev/null; then
    warn "Ollama not found — install from https://ollama.com"
else
    ok "Ollama: $(ollama --version 2>/dev/null | head -1)"
    if ! ollama list 2>/dev/null | grep -q "qwen3:14b"; then
        warn "Model qwen3:14b not found — pulling now (this may take a few minutes)..."
        ollama pull qwen3:14b
        ok "qwen3:14b ready"
    else
        ok "qwen3:14b already present"
    fi
    if ! ollama list 2>/dev/null | grep -q "nomic-embed-text"; then
        warn "nomic-embed-text not found — pulling (needed for Email RAG)..."
        ollama pull nomic-embed-text
        ok "nomic-embed-text ready"
    else
        ok "nomic-embed-text already present"
    fi
fi

# ── 5. Create logs directory ──────────────────
step "Creating logs directory"
mkdir -p logs
ok "logs/ ready"

# ── 6. Main venv ──────────────────────────────
step "Creating main Python environment (venv)"

PYTHON_MAIN=""
for candidate in python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" &>/dev/null; then
        PYTHON_MAIN="$candidate"
        break
    fi
done
[ -z "$PYTHON_MAIN" ] && fail "No Python 3.x found"
ok "Using $PYTHON_MAIN for main venv"

if [ -d "venv" ]; then
    warn "venv already exists — skipping creation"
else
    $PYTHON_MAIN -m venv venv
    ok "venv created"
fi

step "Installing main dependencies"
venv/bin/pip install --upgrade pip
venv/bin/pip install \
    yfinance \
    pandas \
    Flask \
    requests \
    chromadb \
    beautifulsoup4 \
    python-dotenv \
    playwright \
    openpyxl

venv/bin/playwright install chromium
ok "Main dependencies installed"

# ── 7. Verify core files ──────────────────────
step "Verifying core files"
REQUIRED=(
    alerts.py buy_zones.py buy_zones.csv dashboard.py stock_report.py
    email_rag/ingest.py email_rag/query.py
    travel/duffel.py travel/serpapi.py travel/search.py
    ratings/login.py ratings/fetch.py ratings/db.py ratings/query.py
    community/login.py community/fetch.py community/db.py community/query.py community/config.json
    .env
    run_alerts.sh run_dashboard.sh run_ratings.sh run_community.sh
    com.homeai.buyzone.plist com.homeai.dashboard.plist com.homeai.ratings.plist com.homeai.community.plist
)
for f in "${REQUIRED[@]}"; do
    if [ ! -f "$f" ]; then
        fail "Missing file: $f"
    fi
    ok "$f"
done

# ── 8. Permissions ────────────────────────────
step "Setting permissions"
chmod +x run_alerts.sh run_dashboard.sh run_ratings.sh run_community.sh
ok "Shell scripts are executable"

# ── 9. Deploy launchd plists ─────────────────
step "Deploying launchd services"
mkdir -p "$LAUNCH_AGENTS"

PLISTS=(com.homeai.buyzone.plist com.homeai.dashboard.plist com.homeai.ratings.plist com.homeai.community.plist)

for PLIST in "${PLISTS[@]}"; do
    DEST="$LAUNCH_AGENTS/$PLIST"
    launchctl unload "$DEST" 2>/dev/null || true
    cp "$PLIST" "$DEST"
    launchctl load "$DEST"
    ok "$PLIST loaded"
done

# ── 10. Verify services ───────────────────────
step "Verifying services"
sleep 3

check_service() {
    local label="$1"
    local desc="$2"
    if launchctl list | grep -q "$label"; then
        ok "$label ($desc) — RUNNING"
    else
        warn "$label — not detected, check logs/"
    fi
}

check_service "com.homeai.buyzone"  "alerts every 15 min"
check_service "com.homeai.dashboard" "Flask dashboard :5001"
check_service "com.homeai.ratings"    "Ratings fetch daily 08:00"
check_service "com.homeai.community"    "Community fetch every 2h"

# ── Final integrity check ─────────────────────
step "Running integrity check"
bash test.sh
if [ $? -ne 0 ]; then
    warn "Some checks failed — review output above before proceeding"
fi

# ── Done ──────────────────────────────────────
TAILSCALE_IP=$(tailscale ip -4 2>/dev/null || echo "<tailscale-ip>")

echo ""
echo "════════════════════════════════════════"
echo -e "  ${GREEN}Install complete!${NC}"
echo "════════════════════════════════════════"
echo ""
echo "  Open from iPad (Safari via Tailscale):"
echo "  → Dashboard: http://$TAILSCALE_IP:5001"
echo ""
echo "  Logs:"
echo "  → tail -f ~/home-ai/logs/alerts.log"
echo "  → tail -f ~/home-ai/logs/dashboard.log"
echo ""
echo "  Next steps:"
echo "  1. Ratings first-time login:"
echo "       cd ~/home-ai && venv/bin/python ratings/login.py"
echo "  2. Community first-time login:"
echo "       cd ~/home-ai && venv/bin/python community/login.py"
echo "  3. Edit community/config.json — add community URLs and watched authors"
echo "  4. Add Duffel + SerpAPI keys to .env"
echo "  5. Ingest emails (one time, runs overnight):"
echo "       cd ~/home-ai && venv/bin/python email_rag/ingest.py /path/to/archive.pst"
echo "════════════════════════════════════════"
echo ""
