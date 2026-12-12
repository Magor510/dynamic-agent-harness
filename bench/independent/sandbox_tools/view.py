"""Print a file as is, or a CSV file as an aligned table with a data file column."""
import csv
import sys
from pathlib import Path

path = Path(sys.argv[1]) if len(sys.argv) == 2 else None
if path is None or not path.is_file():
    print(f"error: file not found: {sys.argv[1:]}", file=sys.stderr)
    sys.exit(2)
if path.suffix == ".csv":
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    print(f"{'ID':<5}{'NAME':<12}{'REGION':<8}{'CAPACITY':<10}FILE")
    for row in rows:
        print(f"{row['id']:<5}{row['name']:<12}{row['region']:<8}{row['capacity']:<10}data/shipments/{row['id']}.jsonl")
else:
    print(path.read_text(encoding="utf-8").rstrip())
