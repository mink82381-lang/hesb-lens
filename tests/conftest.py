import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from fake_ollama import FakeOllama  # noqa: E402

from hesb_lens.config import Settings  # noqa: E402

SAMPLES = ROOT / "samples"


@pytest.fixture
def ollama():
    fake = FakeOllama()
    yield fake
    fake.close()


@pytest.fixture
def settings(tmp_path, ollama):
    return Settings(data_dir=tmp_path / "data", ollama_url=ollama.url, ai_timeout_seconds=5)


def lines(*texts):
    return [{"text": t, "box": [0, 30 * n, 400, 30 * n + 20], "score": 1.0, "page": 0} for n, t in enumerate(texts)]
