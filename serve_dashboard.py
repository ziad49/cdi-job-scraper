"""
Local dashboard server with Notion refresh endpoint.
Usage: python serve_dashboard.py [port]
"""

import http.server
import json
import os
import subprocess
import sys

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8888
ROOT = os.path.dirname(os.path.abspath(__file__))

# pythonw sets stdout/stderr to None — redirect to devnull to prevent crashes
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")


class DashboardHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def do_POST(self):
        if self.path == "/refresh":
            self.log_message("Refreshing dashboard data from Notion...")
            try:
                result = subprocess.run(
                    [sys.executable, os.path.join(ROOT, "dashboard_data.py")],
                    capture_output=True,
                    text=True,
                    timeout=120,
                    cwd=ROOT,
                )
                if result.returncode == 0:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"ok": True, "output": result.stdout}).encode())
                    self.log_message("Refresh OK")
                else:
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"ok": False, "error": result.stderr}).encode())
                    self.log_message(f"Refresh FAILED: {result.stderr}")
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode())
        else:
            self.send_response(404)
            self.end_headers()


if __name__ == "__main__":
    try:
        with http.server.HTTPServer(("", PORT), DashboardHandler) as httpd:
            print(f"Dashboard: http://localhost:{PORT}/dashboard.html")
            print(f"Refresh endpoint: POST http://localhost:{PORT}/refresh")
            print("Ctrl+C to stop")
            httpd.serve_forever()
    except OSError as e:
        if e.errno == 10048 or "already in use" in str(e).lower():  # WSAEADDRINUSE on Windows
            print(f"Port {PORT} already in use — dashboard server is probably already running.")
        else:
            raise
