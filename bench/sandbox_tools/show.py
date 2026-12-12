"""Print a file in a compact form: JSON as key=value lines, other files verbatim."""
import json
import sys
from pathlib import Path


def show_json(data):
    print(" ".join(f"{k}={v}" for k, v in data.items() if not isinstance(v, (list, dict))))
    for key, items in data.items():
        if not isinstance(items, list):
            continue
        singular = key[:-1] if key.endswith("s") else key
        for item in items:
            if isinstance(item, dict):
                head = f"{singular}={item.get('name', '')}"
                rest = " ".join(f"{k}={v}" for k, v in item.items() if k != "name")
                print(f"{head} {rest}".rstrip())
            else:
                print(f"# {item}")


def main(argv):
    if len(argv) != 2:
        print("usage: python tools/show.py <path>", file=sys.stderr)
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"error: file not found: {argv[1]}", file=sys.stderr)
        return 2
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        show_json(json.loads(text))
    else:
        print(text.rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
