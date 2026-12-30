"""Fetch 15m candles for the EXP-013 pool, 2018-01-01 to 2026-01-01 (2026 is not fetched). Resumable."""
import sys, time
from datetime import datetime, timezone
from pathlib import Path

from argus.data import store, upbit
from argus.experiments import exp013

UTC = timezone.utc
data = Path("data")
start, end = datetime(2018, 1, 1, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC)
done = data / "external" / "exp013_fetched.txt"
done.parent.mkdir(parents=True, exist_ok=True)
have = set(done.read_text().split()) if done.exists() else set()
markets = exp013.fetch_list(data)
for i, m in enumerate(markets):
    if m in have:
        continue
    for attempt in range(5):
        try:
            path = store.candle_path(data, "upbit", m, 15)
            old = [r for r in store.read_candles(path) if r["ts"] < end]
            new = upbit.backfill(m, 15, start, end, datetime.now(UTC))
            store.write_candles(path, store.merge(old, [r for r in new if r["ts"] < end]))
            with done.open("a") as f:
                f.write(m + "\n")
            print(f"{datetime.now():%H:%M:%S} {i + 1}/{len(markets)} {m} {len(new)} bars", flush=True)
            break
        except Exception as e:  # network trouble: wait and try this market again
            print(f"{datetime.now():%H:%M:%S} {m} attempt {attempt + 1} failed: {type(e).__name__}: {e}", flush=True)
            time.sleep(30)
print("finished", flush=True)
