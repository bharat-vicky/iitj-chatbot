"""
sync_server.py — Local File Sync Server for Claude
====================================================
Run this on your PC. It lets Claude push file changes
directly into your project directory over HTTP.

Usage:
    cd C:\\Users\\ASUS\\Downloads\\iitj-chatbot\\iitj-chatbot
    python sync_server.py

Then tell Claude: "sync server is running on port 9000"
Claude will push files directly — no more zip downloads!

Security: Only accepts connections from localhost (127.0.0.1).
          Stop it with Ctrl+C when done.
"""
import http.server
import json
import os
import base64
from pathlib import Path

PORT        = 9000
PROJECT_DIR = Path(__file__).parent.resolve()

class SyncHandler(http.server.BaseHTTPRequestHandler):

    def log_message(self, fmt, *args):
        print(f"  [{self.address_string()}] {fmt % args}")

    def do_GET(self):
        """List files or read a file."""
        if self.path == "/ping":
            self._json({"status": "ok", "project": str(PROJECT_DIR)})

        elif self.path.startswith("/read"):
            rel = self.path[5:].lstrip("/")
            p   = PROJECT_DIR / rel
            if p.exists() and p.is_file():
                self._json({"path": rel, "content": p.read_text(encoding="utf-8", errors="replace")})
            else:
                self._json({"error": f"Not found: {rel}"}, 404)

        elif self.path.startswith("/ls"):
            rel = self.path[3:].lstrip("/") or "."
            p   = PROJECT_DIR / rel
            if p.is_dir():
                items = [{"name": f.name, "type": "dir" if f.is_dir() else "file",
                          "size": f.stat().st_size if f.is_file() else 0}
                         for f in sorted(p.iterdir())]
                self._json({"path": rel, "items": items})
            else:
                self._json({"error": f"Not a directory: {rel}"}, 404)
        else:
            self._json({"error": "Unknown endpoint"}, 404)

    def do_POST(self):
        """Write a file."""
        length  = int(self.headers.get("Content-Length", 0))
        body    = json.loads(self.rfile.read(length))
        rel_path = body.get("path", "").lstrip("/").replace("/", os.sep)
        content  = body.get("content", "")

        if not rel_path:
            self._json({"error": "No path provided"}, 400)
            return

        # Safety: never write outside project dir
        target = (PROJECT_DIR / rel_path).resolve()
        if not str(target).startswith(str(PROJECT_DIR)):
            self._json({"error": "Path outside project"}, 403)
            return

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        print(f"  ✓ Written: {rel_path}  ({len(content)} chars)")
        self._json({"status": "ok", "path": rel_path, "bytes": len(content.encode())})

    def do_DELETE(self):
        """Delete a file (for cleanup)."""
        length  = int(self.headers.get("Content-Length", 0))
        body    = json.loads(self.rfile.read(length)) if length else {}
        rel_path = body.get("path","").lstrip("/").replace("/", os.sep)
        target   = (PROJECT_DIR / rel_path).resolve()
        if target.exists():
            target.unlink()
            self._json({"status": "deleted", "path": rel_path})
        else:
            self._json({"error": "File not found"}, 404)

    def _json(self, data, code=200):
        body = json.dumps(data, indent=2).encode()
        self.send_response(code)
        self.send_header("Content-Type",   "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class LocalOnlyServer(http.server.HTTPServer):
    def server_bind(self):
        # Bind only to localhost for safety
        self.socket.setsockopt(__import__("socket").SOL_SOCKET,
                               __import__("socket").SO_REUSEADDR, 1)
        self.server_address = ("127.0.0.1", PORT)
        super().server_bind()


if __name__ == "__main__":
    print(f"\n{'='*55}")
    print(f"  Claude Sync Server")
    print(f"  Project: {PROJECT_DIR}")
    print(f"  Listening on: http://127.0.0.1:{PORT}")
    print(f"  Stop with: Ctrl+C")
    print(f"{'='*55}\n")
    server = LocalOnlyServer(("127.0.0.1", PORT), SyncHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Server stopped.")
