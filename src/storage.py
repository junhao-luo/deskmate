"""Storage: log readings to data/readings.csv, keep thresholds in data/config.json, and compute daily stats."""
import csv
import json
from pathlib import Path

from rules import DEFAULT_THRESHOLDS

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
CSV_PATH = DATA_DIR / "readings.csv"
CONFIG_PATH = DATA_DIR / "config.json"
FIELDS = ["time", "co2", "temp", "hum", "dist_cm", "light", "ir", "edge", "mic"]
STAT_FIELDS = ["co2", "temp", "hum", "dist_cm", "light", "mic"]


def append_reading(reading, path=CSV_PATH):
    """Append one reading dict as a csv row (header first if the file is new). Returns True on success."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow({k: "" if reading.get(k) is None else reading.get(k) for k in FIELDS})
        return True
    except OSError as e:  # disk full, file open in Excel...: skip this row, keep running
        print(f"Could not write {path.name}: {e}")
        return False


def load_rows(path=CSV_PATH):
    """Return every csv row as a dict of strings, or [] when there is no log yet."""
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except FileNotFoundError:
        return []


def daily_stats(rows):
    """Group rows by date and return {date: {field: {"avg", "max", "min", "n"}}}.

    Empty cells (a failed sensor) are skipped, so one bad read does not pull the average down.
    """
    values = {}  # date -> field -> list of numbers
    for row in rows:
        day = row.get("time", "")[:10]
        if not day:
            continue
        for field in STAT_FIELDS:
            try:
                v = float(row.get(field) or "")
            except ValueError:
                continue
            values.setdefault(day, {}).setdefault(field, []).append(v)
    return {day: {field: {"avg": sum(v) / len(v), "max": max(v), "min": min(v), "n": len(v)}
                  for field, v in fields.items()}
            for day, fields in values.items()}


def load_thresholds(path=CONFIG_PATH):
    """Return saved thresholds merged over the defaults; a missing or broken file gives the defaults."""
    t = dict(DEFAULT_THRESHOLDS)
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        t.update({k: float(v) for k, v in saved.items() if k in t})
    except FileNotFoundError:
        pass
    except (ValueError, TypeError, AttributeError) as e:
        print(f"{path.name} is broken ({e}); using the defaults")
    return t


def save_thresholds(thresholds, path=CONFIG_PATH):
    """Write thresholds to config.json. Returns True on success."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(thresholds, f, indent=2)
        return True
    except OSError as e:
        print(f"Could not save {path.name}: {e}")
        return False


if __name__ == "__main__":
    stats = daily_stats(load_rows())
    if not stats:
        print(f"No readings yet in {CSV_PATH}")
    for day, fields in sorted(stats.items()):
        print(day)
        for field, s in fields.items():
            print(f"  {field:8} avg {s['avg']:8.1f}  max {s['max']:8.1f}  min {s['min']:8.1f}  ({s['n']} rows)")
