#!/usr/bin/env python3
"""
Lightweight mock server to simulate Resend API for local testing.
Usage:
    python scripts/mock_resend_server.py --port 5009
Then run the direct sender with:
    RESEND_API=http://127.0.0.1:5009/emails RESEND_API_KEY=dummy SENDER_EMAIL=test@example.com python scripts/send_direct_resend.py you@example.com
"""
from http.server import HTTPServer, BaseHTTPRequestHandler
import json

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        content_len = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_len).decode('utf-8') if content_len else ''
        print('\n--- Mock Resend Received POST ---')
        print('Path:', self.path)
        print('Headers:')
        for k, v in self.headers.items():
            print(f'  {k}: {v}')
        print('Body (truncated):', body[:1000])
        # Minimal acceptance response similar to Resend
        resp = {'id': 'mock-msg-12345', 'status': 'accepted'}
        self.send_response(202)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(resp).encode('utf-8'))

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=5009)
    args = parser.parse_args()
    server = HTTPServer((args.host, args.port), Handler)
    print(f'Mock Resend server listening on http://{args.host}:{args.port}')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nShutting down')
        server.server_close()
