"""Local mTLS smoke test. Generates disposable identities in a temporary directory."""
import http.client
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
from tone_server import Tone, FRAME, http


def check():
    with tempfile.TemporaryDirectory() as work:
        def identity(name):
            key = str(Path(work, name + ".key"))
            cert = str(Path(work, name + ".crt"))
            subprocess.run([os.environ.get("OPENSSL", "openssl"), "req", "-x509",
                            "-newkey", "rsa:2048", "-nodes", "-days", "1",
                            "-subj", "/CN=" + name, "-addext", "subjectAltName=DNS:" + name,
                            "-keyout", key, "-out", cert], check=True, stderr=subprocess.PIPE)
            return cert, key

        server_cert = identity("localhost")
        client_cert = identity("test-device")
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(*server_cert)
        tls.load_verify_locations(client_cert[0])
        tls.verify_mode = ssl.CERT_REQUIRED
        ctx = ssl.create_default_context(cafile=server_cert[0])
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Tone) as server:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            def request(playback, start):
                c = http.client.HTTPSConnection("localhost", server.server_port,
                                                context=ctx, timeout=3)
                try:
                    c.request("GET", f"/v1/playbacks/{playback}/audio?start_ms={start}")
                    r = c.getresponse()
                    return r.status, r.headers, r.read()
                finally:
                    c.close()
            try:
                try:
                    request("tone", 0)
                    raise AssertionError("Anonymous client accepted")
                except (ssl.SSLError, ConnectionError):
                    pass
                ctx.load_cert_chain(*client_cert)
                for start in (0, 4580, 9980):
                    status, headers, data = request("tone", start)
                    assert status == 200 and headers["X-Start-Ms"] == str(start)
                    assert headers["X-Audio-Profile"] == "pcm16le_16000_mono_v1"
                    assert data == FRAME * ((10000-start)//20)
                assert request("missing", 0)[0] == 404
                assert request("gone", 0)[0] == 410
                assert request("tone", 1)[0] == 416
                assert request("bad", 0)[1]["X-Audio-Profile"] == "invalid"
                try:
                    request("cut", 0)
                    raise AssertionError("Truncation missed")
                except http.client.IncompleteRead as e:
                    assert len(e.partial) == 319
            finally:
                server.shutdown()
                thread.join()
        print("PASS loopback mTLS, unauthenticated rejection, tone, offsets, errors, early EOF")


if __name__ == "__main__":
    check()
