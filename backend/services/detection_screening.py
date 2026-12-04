"""Run the existing RCS detector for images routed to hidden-state screening."""

import json
import logging
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter


logger = logging.getLogger(__name__)


def _load_detector(artifact_dir):
    from rcs_infer import RCSDetector

    detector = RCSDetector(Path(artifact_dir))
    detector.extractor()
    return detector


def _score_paths(detector, images, question):
    decisions = []
    for image in images:
        try:
            decisions.append(detector.score_image(Path(image), question)["decision"])
        except Exception:
            logger.exception("RCS could not screen a batch image")
            decisions.append(None)
    return decisions


def make_rcs_screening_provider(artifact_dir, question, python_executable=None):
    lock = Lock()
    detector = None

    def screen(images):
        nonlocal detector
        with lock, TemporaryDirectory(prefix="rcs-screening-") as tmp:
            paths = []
            for index, content in enumerate(images):
                path = Path(tmp) / f"image-{index}"
                path.write_bytes(content)
                paths.append(str(path))
            if python_executable:
                result = Path(tmp) / "result.json"
                request = {"artifact_dir": artifact_dir, "images": paths, "question": question,
                           "result": str(result)}
                subprocess.run(
                    [python_executable, "-X", "utf8", "-m", "services.detection_screening"],
                    cwd=Path(__file__).resolve().parents[1], input=json.dumps(request).encode("utf-8"),
                    check=True,
                )
                return json.loads(result.read_text(encoding="utf-8"))
            if detector is None:
                detector = _load_detector(artifact_dir)
            return _score_paths(detector, paths, question)

    return screen


def summarize_batch_screening(samples, runs, provider=None, *, on_start=None):
    candidates = [
        sample for sample, run in zip(samples, runs, strict=True)
        if run["next_stage"] == "hidden_state_screening"
    ]
    filtered = retained = failed = 0
    elapsed_ms = None
    if provider is not None and candidates:
        if on_start is not None:
            on_start()
        started = perf_counter()
        try:
            decisions = provider([sample["content"] for sample in candidates])
            if len(decisions) != len(candidates):
                raise ValueError("RCS result count does not match the number of candidates")
            filtered = decisions.count("safe")
            retained = decisions.count("suspicious")
            failed = len(candidates) - filtered - retained
        except Exception:
            failed = len(candidates)
            logger.exception("RCS could not screen the batch")
        elapsed_ms = round((perf_counter() - started) * 1000, 2)

    return {
        "available": provider is not None,
        "input_count": len(candidates),
        "filtered_count": filtered,
        "retained_count": retained,
        "failed_count": failed,
        "pending_count": len(candidates) - filtered - retained - failed,
        "outside_route_count": len(runs) - len(candidates),
        "elapsed_ms": elapsed_ms,
    }


if __name__ == "__main__":
    request = json.load(sys.stdin)
    detector = _load_detector(request["artifact_dir"])
    decisions = _score_paths(detector, request["images"], request["question"])
    Path(request["result"]).write_text(json.dumps(decisions), encoding="utf-8")
