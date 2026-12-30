"""Has a released restate-server talk to the SDK, which speaks V9 of the protocol.

None speaks V9 yet: 1.8.2 knows V8, and runs handlers with V7 at most. All that came since is reading
state without recording it (V8) and a field of calls (V9). The SDK uses neither: only the label differs.
Usage: as_v7.py PORT PORT_OF_THE_SDK
"""
import http.client, http.server, sys

listen, sdk = int(sys.argv[1]), int(sys.argv[2])

class Proxy(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def relay(self):
        chunked = "chunked" in self.headers.get("transfer-encoding", "")
        body = self.chunks() if chunked else self.rfile.read(int(self.headers.get("content-length", 0)))
        to_sdk = http.client.HTTPConnection("127.0.0.1", sdk, timeout=30)
        kind = self.headers.get("content-type", "").replace("invocation.v7", "invocation.v9")
        to_sdk.request(self.command, self.path, body, {"content-type": kind})
        response = to_sdk.getresponse()
        body = response.read()
        if self.path == "/discover": body = body.replace(b'ProtocolVersion":9', b'ProtocolVersion":7')
        self.send_response(response.status)
        self.send_header("content-type", response.getheader("content-type", "").replace("invocation.v9", "invocation.v7"))
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = relay

    def chunks(self):
        body = b""
        while size := int(self.rfile.readline().split(b";")[0], 16):
            body += self.rfile.read(size)
            self.rfile.readline()
        self.rfile.readline()
        return body

    def log_message(self, *_): pass

http.server.ThreadingHTTPServer(("127.0.0.1", listen), Proxy).serve_forever()
