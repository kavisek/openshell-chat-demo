"""Send the same dataset to backend A and backend B and compare the results.

Usage:
    uv run python harness/compare.py [--a URL] [--b URL] [--dataset PATH]
"""

import argparse
import json
import statistics
from pathlib import Path

import httpx

HERE = Path(__file__).parent


def run(base_url: str, rows: list[dict[str, str]]) -> list[dict[str, object]]:
    with httpx.Client(base_url=base_url, timeout=5.0) as client:
        return [client.post("/v1/predict", json={"text": r["text"]}).json() for r in rows]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--a", default="http://127.0.0.1:9002")
    parser.add_argument("--b", default="http://127.0.0.1:9003")
    parser.add_argument("--dataset", type=Path, default=HERE / "dataset.jsonl")
    args = parser.parse_args()

    rows = [json.loads(line) for line in args.dataset.read_text().splitlines() if line.strip()]
    results = {"a": run(args.a, rows), "b": run(args.b, rows)}

    print(f"{'text':<42} {'expected':<9} {'A':<9} {'B':<9}")
    for i, row in enumerate(rows):
        a, b = results["a"][i]["label"], results["b"][i]["label"]
        print(f"{row['text'][:41]:<42} {row['expected']:<9} {a!s:<9} {b!s:<9}")

    print()
    for arm in ("a", "b"):
        res = results[arm]
        correct = sum(r["label"] == row["expected"] for r, row in zip(res, rows, strict=True))
        latency = statistics.median(float(str(r["latency_ms"])) for r in res)
        print(
            f"{arm.upper()} ({res[0]['model']}): accuracy {correct}/{len(rows)}, "
            f"median latency {latency:.3f} ms"
        )
    agree = sum(x["label"] == y["label"] for x, y in zip(results["a"], results["b"], strict=True))
    print(f"A/B agreement: {agree}/{len(rows)}")


if __name__ == "__main__":
    main()
