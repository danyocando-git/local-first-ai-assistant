#!/bin/bash
cd "$(dirname "$0")"
source venv/bin/activate
python alerts.py >> logs/alerts.log 2>&1
