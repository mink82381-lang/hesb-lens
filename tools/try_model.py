"""Compare another AI, or another way of asking, with the present one. Changes nothing in HESB Lens.

    .venv\\Scripts\\python tools\\try_model.py now      IMAGES LABELS --name try-now
    .venv\\Scripts\\python tools\\try_model.py compact  IMAGES LABELS --name try-compact
    .venv\\Scripts\\python tools\\try_model.py nuextract IMAGES LABELS --name try-nu --model hf.co/numind/NuExtract3-GGUF:Q4_K_M

now: exactly as the app asks. compact: the same question, but the answer on one line and without a schema.
nuextract: NuExtract3 with its own kind of question. All go through the same checks and the same score.
Use practice receipts only.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from hesb_lens import ai, evaluate  # noqa: E402

COMPACT = ('\n\nReply with only this JSON, filled in, on one line without extra spaces. Keep this order. Write one part in "items" for each line:\n{shape}')
KINDS = {"seller": "verbatim-string", "address": "verbatim-string", "date": "verbatim-string", "number": "verbatim-string", "currency": "currency",
         "subtotal": "number", "tax": "number", "total": "number", "doc_type": ["receipt", "invoice", "utility_bill"],
         "items": [{"description": "verbatim-string", "quantity": "number", "unit_price": "number", "amount": "number"}]}
PROMPT = ("<|im_start|>user\n【task】structured\n【template_start】{template}【template_end】\n【instructions_start】{help}【instructions_end】\n"
          "【document_start】\n[img-0]\n【document_end】<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n")


class Compact(ai.LocalAI):
    def _ask(self, prompt, image, schema, usable, system=ai.SYSTEM, watch=None):
        if image is None or not set(schema["properties"]) <= set(KINDS):
            return super()._ask(prompt, image, schema, usable, system, watch)
        try:
            value = self._other(prompt, image, schema, system)
            if value is not None and usable(value):
                return value
        except (httpx.HTTPError, ValueError):
            pass
        self.calls.append({"way": "went back to the usual question"})
        return super()._ask(prompt, image, schema, usable, system, watch)

    def _note(self, way, started, reply, text):
        self.calls.append({"way": way, "model": self.s.model, "seconds": round(time.perf_counter() - started, 2), "done_reason": reply.get("done_reason"),
                           "answer_tokens": reply.get("eval_count"), "prompt_tokens": reply.get("prompt_eval_count"), "raw": text})
        return ai.parse_json(text)

    def _options(self):
        return {"temperature": 0, "num_ctx": self.s.context_tokens, "num_predict": self.s.max_answer_tokens}

    def _other(self, prompt, image, schema, system):
        empty = {"items": [{"description": "", "quantity": None, "unit_price": None, "amount": 0}], "total": 0, "subtotal": None, "tax": None}
        shape = json.dumps({k: empty.get(k, "") for k in schema["properties"]}, separators=(",", ":"))
        started = time.perf_counter()
        r = self.http.post("/api/chat", json={"model": self.s.model, "stream": False, "think": False, "keep_alive": "30m", "options": self._options(),
                                              "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt + COMPACT.format(shape=shape), "images": [image]}]}).json()
        return self._note("compact", started, r, (r.get("message") or {}).get("content") or "")


class NuExtract(Compact):
    def _other(self, prompt, image, schema, system):
        lines = [x for x in prompt.split("\n") if x.split(":")[0] in schema["properties"]]
        text = PROMPT.format(template=json.dumps({k: KINDS[k] for k in schema["properties"]}, indent=4), help="\n".join(lines))
        started = time.perf_counter()
        r = self.http.post("/api/generate", json={"model": self.s.model, "raw": True, "stream": False, "keep_alive": "30m", "options": self._options(),
                                                  "prompt": text, "images": [image]}).json()
        return self._note("nuextract", started, r, r.get("response") or "")


if __name__ == "__main__":
    if len(sys.argv) < 4 or sys.argv[1] not in ("now", "compact", "nuextract"):
        sys.exit(__doc__)
    evaluate.LocalAI = {"now": ai.LocalAI, "compact": Compact, "nuextract": NuExtract}[sys.argv[1]]
    sys.exit(evaluate.main(sys.argv[2:]))
