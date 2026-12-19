"""Opt-in synthetic requests only. Read roles.py JSON lines from stdin, write timing and content deltas."""

import json
import os
import sys
import time
from pathlib import Path
import httpx


def run():
    key = (
        os.environ.get("DEEPSEEK_API_KEY")
        or Path(os.environ["BENCH_KEY_FILE"]).read_text().strip()
    )
    with httpx.Client(
        headers={"Authorization": "Bearer " + key}, trust_env=False, timeout=90
    ) as client:
        for i, line in enumerate(sys.stdin):
            task = json.loads(line)
            body = task["body"]
            if (
                i >= 84
                or body["model"] != "deepseek-flash"
                or body["thinking"] != {"type": "disabled"}
                or body["max_tokens"] > 3500
            ):
                raise ValueError("unexpected benchmark request")
            start = time.monotonic()

            def elapsed(start=start):
                return round((time.monotonic() - start) * 1000)

            row = dict(id=task["id"], chunks=[], usage={}, done=False, finish=None)
            try:
                with client.stream(
                    "POST", "https://api.deepseek.com/chat/completions", json=body
                ) as response:
                    response.raise_for_status()
                    for data in response.iter_lines():
                        if not data.startswith("data:"):
                            continue
                        packet = data[5:].strip()
                        if packet == "[DONE]":
                            row["done"] = True
                            break
                        frame = json.loads(packet)
                        if frame.get("usage"):
                            row["usage"] = frame["usage"]
                        for choice in frame["choices"]:
                            row["finish"] = choice.get("finish_reason") or row["finish"]
                            text = choice["delta"].get("content")
                            if text:
                                row["chunks"].append([elapsed(), text])
            except (httpx.HTTPError, ValueError, KeyError) as e:
                row["error"] = type(e).__name__
            print(json.dumps(dict(row, ms=elapsed())), flush=True)
            if row.get("error"):
                return


if __name__ == "__main__" and sys.argv[1:] == ["--live"]:
    run()
