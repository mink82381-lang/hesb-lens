"""Which shop names does HESB Lens find on receipts that also name a company? Needs no AI.

    .venv\\Scripts\\python tools\\try_shop.py IMAGES LABELS [ANSWERS.json]

ANSWERS.json comes from tools\\time_batch.py --answers and gives the sellers that were read. Without it, the keys are used.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hesb_lens import __version__  # noqa: E402
from hesb_lens.config import load  # noqa: E402
from hesb_lens.pipeline import prepare  # noqa: E402
from hesb_lens.strict import shop_sign  # noqa: E402


def main() -> int:
    images, labels = map(Path, sys.argv[1:3])
    read = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")) if len(sys.argv) > 3 else {}
    settings, count, found = load(), 0, 0
    for f in sorted(images.iterdir()):
        path = labels / f"{f.stem}.json"
        if not path.exists():
            continue
        truth = json.loads(path.read_text(encoding="utf-8"))
        seller = read[f.name]["fields"]["seller"][0] if f.name in read else truth.get("company", "")
        shop = shop_sign(prepare(f.name, f.read_bytes(), settings)["lines"], seller)
        count, found = count + 1, found + bool(shop)
        if shop:
            print(f"{f.stem}: {shop} | issued by {seller} | key: {truth.get('company', '')} | other names: {truth.get('other_printed_names', '')}")
    print(f"{__version__}: {count} receipts, a shop name on {found}. Check each one by eye.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
