"""Store only the current workflow's artifacts, preserving same-day history."""
import json
import os
import re
from datetime import date
from pathlib import Path


def archive(source, results, run_id, attempt):
    data = source.read_bytes()
    record = json.loads(data)
    runner = record["runner"]
    label = runner["label"]
    if (not re.fullmatch(r"[a-z0-9-]+", label) or source.parent.name != f"results-{label}"
            or str(runner["github_run"]) != run_id or not run_id.isdecimal() or not attempt.isdecimal()):
        raise ValueError(f"Unexpected result origin: {source}")
    day = date.fromisoformat(record["generated_utc"][:10])
    folder = results / day.isoformat() / label
    dest = folder / "results.json"
    if dest.exists():
        if dest.read_bytes() == data:
            return dest
        # A retry of one platform also downloads the successful platforms'
        # original artifacts. Do not count those measurements twice.
        for saved in folder.glob(f"{run_id}-*/results.json"):
            if saved.read_bytes() == data:
                return saved
        dest = folder / f"{run_id}-{attempt}" / "results.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("xb") as stream:
        stream.write(data)
    return dest


if __name__ == "__main__":
    sources = sorted(Path("_artifacts").glob("results-*/results.json"))
    if not sources:
        raise SystemExit("No benchmark artifacts to archive")
    for source in sources:
        print(archive(source, Path("results"), os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]))
