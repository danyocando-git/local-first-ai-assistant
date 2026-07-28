#!/bin/bash
cd "$(dirname "$0")"
source venv/bin/activate
python dashboard.py >> logs/dashboard.log 2>&1
