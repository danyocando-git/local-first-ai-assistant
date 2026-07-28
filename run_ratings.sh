#!/bin/bash
cd "$(dirname "$0")"
source venv/bin/activate
python ratings/fetch.py >> logs/ratings.log 2>&1
