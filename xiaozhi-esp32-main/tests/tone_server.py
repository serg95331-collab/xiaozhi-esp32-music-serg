"""Isolated bench only. Use a dedicated CA for one test device."""
import argparse
import http.server
import math
import re
import ssl
import struct

DURATION = 10000
FRAME = b"".join(struct.pack("<h", round(1500 * math.sin(2*math.pi*500*i/16000)))
                 for i in range(320))


class Tone(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        match = re.fullmatch(r"/v1/playbacks/(tone|cut|bad|gone)/audio\?start_ms=([0-9]{1,7})", self.path)
        if not match:
            return self.send_error(404)
        name, ms = match[1], int(match[2])
        if ms % 20 or ms >= DURATION:
            return self.send_error(416)
        if name == "gone":
            return self.send_error(410)
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("X-Audio-Profile", "invalid" if name == "bad" else "pcm16le_16000_mono_v1")
        self.send_header("X-Start-Ms", str(ms))
        self.send_header("Content-Length", str((DURATION-ms)*32))
        self.end_headers()
        try:
            if name == "cut":
                self.wfile.write(FRAME[:319])
                return
            for _ in range(ms, DURATION, 20):
                self.wfile.write(FRAME)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            pass


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for option in ("bind", "cert", "key", "client-ca"):
        p.add_argument("--" + option, required=True)
    args = p.parse_args()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(args.cert, args.key)
    ctx.load_verify_locations(args.client_ca)
    ctx.verify_mode = ssl.CERT_REQUIRED
    with http.server.ThreadingHTTPServer((args.bind, 443), Tone) as server:
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        server.serve_forever()
