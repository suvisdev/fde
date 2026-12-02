"""검색 데모 로컬 서버 (표준 라이브러리만). http://localhost:8010

GET /                 → ../frontend/search_demo.html
GET /api/search?q=..&k=5 → vector_search 결과
GET /api/chunks       → DB의 청크 전체
GET /api/questions    → test_questions.json
실행: venv\\Scripts\\python.exe rag\\backend\\server.py
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from search import all_chunks, vector_search

BASE = Path(__file__).resolve().parent
HTML = BASE.parent / "frontend" / "search_demo.html"
QUESTIONS = BASE / "test_questions.json"
PORT = 8010


class Handler(BaseHTTPRequestHandler):
    def _send(self, body, ctype, status=200):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, status=200):
        self._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", status)

    def do_GET(self):
        url = urlparse(self.path)
        qs = parse_qs(url.query)
        if url.path == "/":
            self._send(HTML.read_bytes(), "text/html; charset=utf-8")
        elif url.path == "/api/search":
            q = qs.get("q", [""])[0].strip()
            if not q:
                return self._json({"error": "q가 비어 있음"}, 400)
            k = max(1, min(int(qs.get("k", ["5"])[0]), 66))
            self._json({"query": q, "k": k, "results": vector_search(q, k)})
        elif url.path == "/api/chunks":
            self._json(all_chunks())
        elif url.path == "/api/questions":
            self._send(QUESTIONS.read_bytes(), "application/json; charset=utf-8")
        else:
            self._json({"error": "not found"}, 404)

    def log_message(self, fmt, *args):
        print("[server]", fmt % args)


if __name__ == "__main__":
    vector_search("준비", 1)  # 모델·DB를 미리 올려서 첫 검색이 느리지 않게
    print(f"http://localhost:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
