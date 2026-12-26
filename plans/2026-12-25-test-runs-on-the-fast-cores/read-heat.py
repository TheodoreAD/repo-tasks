"""CPU package temperature and watts, by how many test workers the ledger has out.

    python plans/2026-12-25-test-runs-on-the-fast-cores/read-heat.py [minutes, 35 by default]

Reads only, and starts no load. It needs LibreHardwareMonitor running with its web server on port
8085 and an Intel processor, whose sensor ids it names. A sample every 5 s; run it with the
project's Python, which has `repo_tasks`.
"""

import json
import statistics
import sys
import time
import urllib.request

from repo_tasks.ledger import default_ledger

PAGE = "http://localhost:8085/data.json"
SENSORS = {"/intelcpu/0/temperature/16": "temp", "/intelcpu/0/power/0": "watts"}
LIMIT = 70


def walk(node: dict, found: dict[str, float]) -> None:
    if name := SENSORS.get(node.get("SensorId", "")):
        found[name] = float(node["Value"].split()[0].replace(",", "."))
    for child in node.get("Children", []):
        walk(child, found)


def sample() -> dict[str, float] | None:
    found: dict[str, float] = {}
    try:
        with urllib.request.urlopen(PAGE, timeout=4) as page:
            walk(json.load(page), found)
    except OSError:
        return None
    found["workers"] = sum(default_ledger().claimed())
    return found if len(found) == len(SENSORS) + 1 else None


def line(label: str, chosen: list[dict[str, float]], total: int) -> str:
    temps = [row["temp"] for row in chosen]
    return (
        f"{label}: {len(chosen)} samples ({len(chosen) / total:.0%}), median {statistics.median(temps):.0f} C, "
        f"max {max(temps):.0f} C, above {LIMIT} C {sum(t > LIMIT for t in temps) / len(temps):.0%}, "
        f"{statistics.median(row['watts'] for row in chosen):.0f} W"
    )


def main() -> None:
    ends = time.monotonic() + 60 * float(sys.argv[1] if len(sys.argv) > 1 else 35)
    rows: list[dict[str, float]] = []
    while time.monotonic() < ends:
        if row := sample():
            rows.append(row)
        time.sleep(5)
    if not rows:
        sys.exit(f"nothing read from {PAGE}")
    print(line("all", rows, len(rows)))
    for low, high in ((0, 0), (1, 2), (3, 4), (5, 6), (7, 99)):
        if chosen := [row for row in rows if low <= row["workers"] <= high]:
            print(line(f"workers out {low}-{high}", chosen, len(rows)))


if __name__ == "__main__":
    main()
