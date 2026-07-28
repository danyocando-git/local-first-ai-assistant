#!/bin/bash
cd "$(dirname "$0")"
source venv/bin/activate
python community/fetch.py >> logs/community.log 2>&1
