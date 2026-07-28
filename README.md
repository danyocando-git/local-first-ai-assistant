# local-first-ai-assistant

**A private, local-first AI assistant that runs entirely on a home Mac Mini — market alerts, on-demand research, document search and travel search, driven by a local LLM. No cloud, no data leaving the device.**

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-000000?logo=flask&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-000000?logo=ollama&logoColor=white)
![ChromaDB](https://img.shields.io/badge/ChromaDB-FF6F61)
![License: MIT](https://img.shields.io/badge/License-MIT-green)

> Built for a real client with a hard privacy requirement. All client, service and personal identifiers have been removed — this repository showcases the **architecture and engineering**, not anyone's private setup.

---

## The brief

Build a genuinely useful AI assistant for a private trader who travels constantly — but with one non-negotiable rule: **everything runs locally.** No cloud LLMs, no third-party servers, no data leaving the house. The user reaches it from an iPad over a private encrypted network (Tailscale) through a Flask dashboard that looks and feels like a chat app — but is 100% local.

## Architecture principle

The machine is the **executor**; the LLM is the **analyst only**. Python fetches live data, runs scrapers and manages the databases; the local LLM receives *structured* data and reasons over it — it never invents financial figures from its own weights. This keeps answers grounded and auditable.

## What it does

- **Buy-zone alerts** — watches a personal watchlist and fires state-aware alerts only when a price enters a configured zone (no spam).
- **On-demand stock reports** — live price + buy zone + analyst consensus + Fibonacci levels + news, from the dashboard chat.
- **Ratings & portfolio tracking** — scrapes a stock-ratings provider and a subscription portfolio service into a local SQLite DB with history.
- **Document search (RAG)** — ingests personal email archives into a local vector DB (ChromaDB, local embeddings) for semantic search.
- **Travel search** — flights and hotels via API (only the search query leaves the device, never personal data).
- **Community monitoring** — watches selected authors on a community platform and surfaces new posts, with semantic search.
- **Local chat** — one Flask dashboard, one local LLM, routing every command to the right Python tool.

## Tech stack

`Python` · `Flask` (dashboard + chat) · `Ollama` (local LLM + embeddings) · `ChromaDB` (local vector DB) · `SQLite` · `Playwright` (browser automation) · `yfinance` · `Tailscale` (private remote access) · `launchd` (native macOS scheduling)

## Modules

```
dashboard.py        # Flask dark UI + chat, routes commands to tools
alerts.py           # state-aware buy-zone alerts
buy_zones.py        # price vs. zone comparison
stock_report.py     # live price + zone + consensus + Fibonacci + news
ratings/            # ratings provider + portfolio service → SQLite (+ history)
community/          # community-platform scraping → SQLite + ChromaDB
email_rag/          # email archive → ChromaDB semantic search
travel/             # flights (Duffel) + hotels (SerpAPI) search
com.homeai.*.plist  # launchd schedulers (alerts, dashboard, fetchers)
install.sh          # one-command setup
```

## Design decisions

- **launchd, not cron** — native macOS, more reliable for an always-on home server.
- **Local embeddings & LLM (Ollama)** — no PyTorch dependency, no API keys for the core AI, nothing leaves the device.
- **Dual store** — SQLite for structured data + ChromaDB for semantic search, a consistent pattern across email, ratings and community.
- **Deterministic data, LLM reasoning** — the model only ever sees data Python has already fetched and structured.

## A note on privacy & data

No credentials, login sessions, databases, watchlists or personal data are included in this repository. `.env`, browser `storage_state`, all databases and personal archives are git-ignored and were never committed. Config files ship as examples only.

---

*MIT licensed. Built as a client engagement; published anonymised, with permission, as a portfolio piece.*
