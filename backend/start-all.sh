#!/usr/bin/env bash
set -e
python -m app.db.init
python -m app.indexer.worker &
python -m app.keepers &
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
