#!/bin/bash
cd "$(dirname "$0")"
source venv/bin/activate
python -m ratings.portfolio --sync-trades >> logs/svc.log 2>&1
