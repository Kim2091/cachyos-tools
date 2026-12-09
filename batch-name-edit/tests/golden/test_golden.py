import json
import os

from golden.corpus import HERE, compute


def test_golden_corpus_unchanged():
    with open(os.path.join(HERE, "expected.json"), encoding="utf-8") as f:
        expected = json.load(f)
    assert compute() == expected, "transform output changed: regenerate and re-review tests/golden/REVIEW.md"
