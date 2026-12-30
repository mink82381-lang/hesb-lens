"""Settings. Edit settings.toml in the project folder, not this file."""
import os
import tomllib
from pathlib import Path

from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseModel):
    data_dir: Path = ROOT / "data"
    port: int = Field(8765, ge=1024, le=65535)

    phone_port: int = Field(8766, ge=1024, le=65000)  # used only while "Use your phone" is open

    organisation: str = ""          # printed at the top of reports

    grid: str = "Peninsular Malaysia"  # whose electricity it is, for the carbon: Peninsular Malaysia, Sabah or Sarawak

    # Image AI (Ollama)
    ai_enabled: bool = True
    ollama_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3.5:4b"
    fast_model: str = "hesb-qwen3.5-mtp"         # a faster build of the same AI, used instead of model when it is installed
    draft_tokens: int = Field(6, ge=0, le=16)  # how many word pieces the faster build guesses ahead
    ai_timeout_seconds: int = 300
    ai_keep_minutes: int = Field(30, ge=1)  # how long the AI stays in memory after its last work
    context_tokens: int = 8192
    max_answer_tokens: int = 3000
    image_longest_side: int = 2400
    enlarge_small_to: int = 2000    # show the AI a small picture enlarged (at most 2x) to this longest side; 0 = off
    second_ai_look: bool = True     # when an answer is in doubt, the AI reads the page again at another size
    short_second_look: bool = False # the second look asks only about the answers in doubt: faster
    short_answers: bool = False     # the AI writes each item as one line of text: faster

    # Reading
    day_first: bool = True          # 03/04/2026 means 3 April
    default_currency: str = "MYR"
    max_file_mb: int = 25
    max_zip_mb: int = 500
    max_files_per_upload: int = 500
    max_pages: int = 10


def load(path: Path | None = None) -> Settings:
    path = path or ROOT / "settings.toml"
    values = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if os.environ.get("HESB_LENS_DATA"):
        values["data_dir"] = os.environ["HESB_LENS_DATA"]
    settings = Settings(**values)
    if not settings.data_dir.is_absolute():
        settings.data_dir = ROOT / settings.data_dir
    return settings
