"""Observe the synthetic release page without changing its deployment."""

import argparse
import csv
import re
import sys
import time
from datetime import datetime, timezone
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description="Record the public V1/V2 smoke page once per interval.")
    parser.add_argument("url", help="Synthetic public page URL (do not include credentials)")
    parser.add_argument("--output", required=True, help="CSV evidence file")
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args()
    if args.samples < 1 or args.interval <= 0 or args.timeout <= 0:
        parser.error("samples, interval and timeout must be positive")

    failures = 0
    with open(args.output, "w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["utc", "status", "elapsed_ms", "version", "result"])
        start = monotonic()
        for index in range(args.samples):
            time.sleep(max(0, start + index * args.interval - monotonic()))
            timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            started = monotonic()
            status, version, result = "", "", "error"
            try:
                request = Request(args.url, headers={"Cache-Control": "no-cache"})
                with urlopen(request, timeout=args.timeout) as response:
                    status = response.status
                    body = response.read(1024 * 1024 + 1)
                    if len(body) > 1024 * 1024:
                        result = "body_too_large"
                    else:
                        page = body.decode("utf-8", errors="replace")
                        matches = re.findall(r'data-version=["\'](v[12])["\']', page)
                        if len(matches) == 1:
                            version = matches[0]
                        required = "주말 코딩 클래스" in page and "수강 신청" in page
                        if version == "v2":
                            required = required and "AB-1234" in page
                        result = "ok" if status == 200 and version and required else "invalid_content"
            except HTTPError as error:
                status, result = error.code, "http_error"
            except (URLError, TimeoutError, OSError, ValueError):
                result = "request_error"
            elapsed = round((monotonic() - started) * 1000, 1)
            failures += result != "ok"
            writer.writerow([timestamp, status, elapsed, version, result])
            output.flush()
    print(f"samples={args.samples} failures={failures} evidence={args.output}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
