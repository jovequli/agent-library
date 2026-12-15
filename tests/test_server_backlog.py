"""A page load opens dozens of connections at once; none may be refused."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request

from agent_library.core import LibraryStore
from agent_library.server import make_server

PATHS = ["/", "/app.js", "/style.css", "/i18n.js", "/vendor/icons/deepseek.svg", "/vendor/icons/codex.svg"]
BURST = 80
ROUNDS = 5


class ConnectionBurstTests(unittest.TestCase):
    def test_burst_of_parallel_requests_all_succeed(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with tempfile.TemporaryDirectory() as temp:
            server = make_server(LibraryStore(Path(temp) / "home"))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]

                def fetch(i):
                    try:
                        with opener.open(f"http://127.0.0.1:{port}{PATHS[i % len(PATHS)]}", timeout=10) as response:
                            response.read()
                            return None
                    except Exception as error:
                        return f"{type(error).__name__}: {error}"

                failures = []
                with ThreadPoolExecutor(max_workers=BURST) as pool:
                    for _ in range(ROUNDS):
                        failures += [f for f in pool.map(fetch, range(BURST)) if f]
                self.assertEqual(failures, [], f"{len(failures)} of {BURST * ROUNDS} requests failed")
            finally:
                server.shutdown()
                server.server_close()
                server.application.executor.shutdown(wait=True)
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
