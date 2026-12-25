#!/bin/bash
# With the SOS process stopped, every request for help must still be answered by the main API.
# Uses the real Caddyfile, and two stand-ins that say who they are and repeat what they received.
set -euo pipefail
cd "$(dirname "$0")"
work="$(mktemp -d)"
trap 'docker rm -f fb-api fb-sos fb-caddy >/dev/null 2>&1; docker network rm fb >/dev/null; rm -r "$work"' EXIT
cat > "$work/echo.py" <<'PY'
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class Echo(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200); self.end_headers()
        self.wfile.write(sys.argv[1].encode() + b" got " + body)
HTTPServer(("", 8000), Echo).serve_forever()
PY
chmod -R a+rX "$work"

docker network create fb >/dev/null
for name in api sos; do
  docker run -d --name "fb-$name" --network fb --network-alias "$name" -v "$work:/w:ro" \
    python:3.13-slim python /w/echo.py "$name" >/dev/null
done
docker run -d --name fb-caddy --network fb -p 127.0.0.1:18080:80 -e SITE=:80 \
  -v "$PWD/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2.10-alpine >/dev/null
sleep 6

ask() { curl --silent --max-time 10 --data help http://127.0.0.1:18080/api/v1/incidents || true; }
expect() {
  local answer; answer="$(ask)"
  [ "$answer" = "$1 got help" ] || { echo "FAILED: expected $1, got: ${answer:-nothing}"; exit 1; }
}
expect sos
docker rm -f fb-sos >/dev/null
for _ in $(seq 15); do expect api; sleep 1; done
echo "All 16 requests were answered, 15 of them while the SOS process was down."
