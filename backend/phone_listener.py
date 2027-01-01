"""Opt-in MacroDroid relay for trusted private Wi-Fi only."""
import argparse
import re
import socket
from urllib.parse import urlsplit
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Interface


class PhoneHandler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        # Never log request URLs, headers or message bodies.
        pass

    def reply(self, status, body=b""):
        print(f"Phone {self.client_address[0]} {self.command} -> {status}", flush=True)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/health" and urlsplit(self.path).path != "/api/device/pending":
            return self.reply(404)
        self.forward()

    def do_POST(self):
        if self.path == "/api/notification":
            print(f"DIAG relay notification content_type={self.headers.get_content_type()!r} auth={'present' if bool(self.headers.get('X-Webhook-Token')) else 'missing'}", flush=True)
        if self.path not in ("/api/notification", "/api/device/dispatch", "/api/device/ack") and not re.fullmatch(
            r"/api/device/[a-f0-9]{32}/(?:claim|report)", self.path
        ):
            return self.reply(404)
        if self.headers.get_content_type() != "application/json":
            print("DIAG relay notification rejection reason=content_type", flush=True)
            return self.reply(415)
        if "Transfer-Encoding" in self.headers:
            return self.reply(411)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.reply(400)
        if not 0 < length <= 256 * 1024:
            return self.reply(413)
        self.forward(self.rfile.read(length))

    def forward(self, body=None):
        conn = HTTPConnection("127.0.0.1", 5000, timeout=15)
        try:
            headers = {"Content-Type": "application/json",
                       "X-Webhook-Token": self.headers.get("X-Webhook-Token", "")}
            conn.request(self.command, self.path, body, headers)
            response = conn.getresponse()
            status = response.status
            if self.path == "/api/notification":
                print(f"DIAG relay upstream status={status}", flush=True)
            data = response.read()
            if self.path == "/health":
                data = b'{"connected":true}' if status == 200 else b'{"connected":false}'
        except (HTTPException, OSError, ValueError):
            return self.reply(502)
        finally:
            conn.close()
        self.reply(status, data)


def serve(interface, phone=None):
    if not interface.ip.is_private or interface.ip.is_unspecified or interface.network.prefixlen < 24:
        raise ValueError("Use a private Wi-Fi IPv4 address with /24 or narrower subnet")
    if phone and phone not in interface.network:
        raise ValueError("Phone is outside the Wi-Fi subnet")

    class LocalServer(ThreadingHTTPServer):
        allow_reuse_address = False

        def server_bind(self):
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

        def verify_request(self, request, address):
            peer = IPv4Address(address[0])
            return peer in interface.network and (not phone or peer in (phone, interface.ip))

    with LocalServer((str(interface.ip), 5000), PhoneHandler) as server:
        print(f"Listening on {interface.ip}:5000", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("interface", type=IPv4Interface, help="PC Wi-Fi address and prefix, e.g. 192.168.1.3/24")
    parser.add_argument("--phone", type=IPv4Address)
    args = parser.parse_args()
    serve(args.interface, args.phone)
