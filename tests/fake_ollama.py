"""A pretend Ollama for the automated tests. It never reads the picture: the test decides the reply."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeOllama:
    def __init__(self, model="qwen3.5:4b", port=0):
        self.replies, self.requests, self.models, self.loads, outer = [], [], [model], [], self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, value, code=200):
                body = json.dumps(value).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self._send({"version": "0.40.18"} if self.path == "/api/version" else
                           {"models": [{"name": m, "digest": "abc123def456789"} for m in outer.models]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/generate":  # loading or unloading the model
                    outer.loads.append(body)
                    return self._send({"done": True, "done_reason": "load"})
                outer.requests.append(body)
                reply = outer.replies.pop(0) if len(outer.replies) > 1 else outer.replies[0]
                reply = reply(body) if callable(reply) else reply
                if isinstance(reply, int):
                    return self._send({"error": "test error"}, reply)
                if isinstance(reply, dict):
                    reply = json.dumps(reply)
                end = {"done": True, "done_reason": "stop", "eval_count": 10, "prompt_eval_count": 20}
                if not body.get("stream"):
                    return self._send({"message": {"role": "assistant", "content": reply}, **end})
                parts = [{"message": {"role": "assistant", "content": reply[i:i + 7]}, "done": False} for i in range(0, len(reply), 7)]
                data = b"".join(json.dumps(p).encode() + b"\n" for p in [*parts, {"message": {"role": "assistant", "content": ""}, **end}])
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


RECEIPT = {"doc_type": "receipt", "seller": "KEDAI RUNCIT CONTOH SDN BHD", "address": "12, JALAN CONTOH 3, TAMAN CONTOH, 05400 ALOR SETAR, KEDAH",
           "date": "14/11/2026", "number": "KR-004512", "currency": "RM", "subtotal": "27.37", "tax": "", "total": "27.35",
           "items": [{"description": "BERAS WANGI 1KG", "quantity": "2", "unit_price": "6.50", "amount": "13.00"},
                     {"description": "SUSU SEGAR 1L", "quantity": "1", "unit_price": "7.90", "amount": "7.90"},
                     {"description": "ROTI GANDUM", "quantity": "1", "unit_price": "4.20", "amount": "4.20"},
                     {"description": "SABUN MANDI", "quantity": "1", "unit_price": "2.27", "amount": "2.27"}]}
CAFE = {"doc_type": "receipt", "seller": "RESTORAN SELERA CONTOH", "address": "NO. 8, LORONG CONTOH 2, 08000 SUNGAI PETANI, KEDAH",
        "date": "03/12/2026", "number": "20871", "currency": "MYR", "subtotal": "23.80", "tax": "1.43", "total": "25.52",
        "items": [{"description": "NASI LEMAK AYAM", "quantity": "2", "unit_price": "8.50", "amount": "17.00"},
                  {"description": "TEH TARIK", "quantity": "2", "unit_price": "2.50", "amount": "5.00"},
                  {"description": "ROTI CANAI", "quantity": "1", "unit_price": "1.80", "amount": "1.80"}]}  # total has two digits swapped on purpose
BILL = {"doc_type": "utility_bill", "seller": "CONTOH TENAGA SDN BHD", "address": "1, JALAN CONTOH, 50000 KUALA LUMPUR", "date": "05/11/2026",
        "number": "CT-88120045", "currency": "MYR", "subtotal": "", "tax": "", "total": "187.85", "items": []}
BILL_DETAILS = {"account_number": "220045678901", "period_start": "04/10/2026", "period_end": "03/11/2026", "usage_kwh": "312", "tariff": "", "maximum_demand": None,
                "previous_balance": "48.20", "current_charges": "139.65", "due_date": "04/12/2026"}
