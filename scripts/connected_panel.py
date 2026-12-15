"""Explicit opt-in for an isolated Docker run from the research panel."""

import webbrowser

from erasemap.live_stores_cli import build_server
from experiments.run_connected import run

if __name__ == "__main__":
    server, origin, token = build_server(connected=run)
    with server:
        address = f"{origin}/#token={token}"
        print(address, flush=True)
        webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
