"""Run the original offline documents through a disposable, loopback-only nginx."""

import argparse
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

HERE = Path(__file__).resolve().parent
APPS = HERE.parents[2] / "apps"
HOST = "127.0.0.1"
JSON_BODY = b'{"errorCode":"SITE_UNPUBLISHED"}'


class Origin(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        status = self.server.response
        body = JSON_BODY
        content_type = "application/json"
        if self.server.preview:
            # Every new demo URL fails once. Retrying the original URL returns 200.
            status = 200 if self.path in self.server.visited else 503
            self.server.visited.add(self.path)
            body = "로컬 오류 화면 시험 · 원래 주소에서 HTTP 200 응답을 받았습니다.".encode()
            content_type = "text/plain; charset=utf-8"
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET


def request(port, path, method="GET"):
    client = HTTPConnection(HOST, port, timeout=3)
    try:
        client.request(method, path)
        result = client.getresponse()
        return result.status, result.headers, result.read()
    finally:
        client.close()


@contextmanager
def nginx(binary, origin_port, port):
    with TemporaryDirectory(prefix="grigo-nginx-") as tmp:
        root = Path(tmp)
        (root / "logs").mkdir()
        for app in ("studio", "runtime-web"):
            shutil.copyfile(APPS / app / "offline/unavailable.html", root / f"{app}.html")
        # Substitute only the two installation paths. No host config or credentials.
        include = (HERE / "offline-pages.inc").read_text(encoding="utf8")
        include = include.replace("/etc/nginx/grigo/", f"{root}/")
        include = include.replace("/var/www/grigo-offline/current/", f"{root}/")
        (root / "offline-pages.inc").write_text(include, encoding="utf8")
        (root / "origin.inc").write_text(f"proxy_pass http://{HOST}:{origin_port};\n")
        conf = root / "nginx.conf"
        conf.write_text(f"""
daemon off;
master_process off;
pid logs/nginx.pid;
error_log logs/errors.log;
events {{}}
http {{
    access_log off;
    client_body_temp_path logs/client;
    proxy_temp_path logs/proxy;
    fastcgi_temp_path logs/fastcgi;
    scgi_temp_path logs/scgi;
    uwsgi_temp_path logs/uwsgi;
    server {{
        listen {HOST}:{port};
        include offline-pages.inc;
        location / {{ include origin.inc; }}
    }}
}}
""")
        cmd = [binary, "-p", tmp + "/", "-c", str(conf)]
        syntax = subprocess.run([*cmd, "-T"], capture_output=True, text=True, check=False)
        if syntax.returncode:
            raise RuntimeError(syntax.stderr)
        # Deployment detects only an active include, never a stray file.
        assert f"# configuration file {root}/offline-pages.inc:" in syntax.stdout.splitlines()
        with subprocess.Popen(cmd, stderr=subprocess.PIPE) as server:
            try:
                for _ in range(100):
                    if server.poll() is not None:
                        raise RuntimeError(server.stderr.read().decode())
                    try:
                        with socket.create_connection((HOST, port), timeout=0.1):
                            break
                    except OSError:
                        time.sleep(0.05)
                else:
                    raise RuntimeError("nginx did not start")
                yield
            finally:
                server.terminate()
                server.wait(timeout=5)


def check_page(port, path, app, code):
    status, headers, body = request(port, path)
    assert status == code, (path, status)
    assert headers.get_content_type() == "text/html"
    assert headers.get("Cache-Control") == "no-store"
    assert body == (APPS / app / "offline/unavailable.html").read_bytes(), path


def check(origin, port):
    for code in (502, 503, 504):
        origin.response = code
        for path in ("/", "/?other=site", "/?website=one"):
            check_page(port, path, "studio", code)
        for path in ("/?site=one", "/?x=1&site=two", "/?site=", "/class", "/class/", "/class/index.html"):
            check_page(port, path, "runtime-web", code)
        for path, verb in (("/sites/founder-a", "GET"), ("/v1/sites", "POST"), ("/auth/me", "GET")):
            status, headers, body = request(port, path, verb)
            assert (status, headers.get_content_type(), body) == (code, "application/json", JSON_BODY)
    assert request(port, "/__grigo_unavailable.html")[0] == 404
    origin.response = 200
    assert request(port, "/")[0] == request(port, "/?site=sample")[0] == 200


def run(binary, preview_port=None):
    with socket.socket() as port_probe:
        port_probe.bind((HOST, preview_port or 0))
        port = port_probe.getsockname()[1]

    with HTTPServer((HOST, 0), Origin) as origin:
        origin.response = 200
        origin.preview = preview_port is not None
        origin.visited = set()
        with nginx(binary, origin.server_port, port):
            thread = Thread(target=origin.serve_forever, daemon=True)
            thread.start()
            try:
                if origin.preview:
                    print(f"Studio http://{HOST}:{port}/#make", flush=True)
                    print(f"Visitor http://{HOST}:{port}/?site=demo", flush=True)
                    while thread.is_alive():
                        thread.join(timeout=1)
                    return
                check(origin, port)
            finally:
                origin.shutdown()
                thread.join()
            origin.server_close()
            # Connection refused at nginx, without any reply from the application.
            check_page(port, "/", "studio", 502)
            check_page(port, "/?site=demo", "runtime-web", 502)
    print("OK: 502/503/504, both HTML pages, original API JSON, retry 200, upstream offline")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nginx", default="nginx", help="Local nginx binary")
    parser.add_argument("--preview", type=int, metavar="PORT", help="Serve the retry demo until Ctrl+C")
    args = parser.parse_args()
    try:
        run(args.nginx, args.preview)
    except KeyboardInterrupt:
        pass
