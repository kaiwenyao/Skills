import http.server


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"hello v1\n")


http.server.HTTPServer(("0.0.0.0", 8000), H).serve_forever()
