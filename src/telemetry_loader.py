import json


def load_shots(path):
    with open(path, encoding="utf-8") as f:
        events = json.load(f)
    shots = [e for e in events if e.get("action") == "shoot"]
    return sorted(shots, key=lambda e: e["millis"])