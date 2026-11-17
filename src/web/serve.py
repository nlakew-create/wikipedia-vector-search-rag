"""Start the web app with safe server settings.

    python src/web/serve.py            # http://127.0.0.1:8000
    APP_HOST=0.0.0.0 APP_PORT=8000 python src/web/serve.py   (in Docker)

uvicorn trusts X-Forwarded-For from 127.0.0.1 by default and then reports
the forwarded address as the client. Anyone could send that header and
get a fresh rate limit per request, so proxy headers are off here. Behind
a real reverse proxy, list its address in APP_TRUSTED_PROXIES instead
(the app then reads X-Forwarded-For itself, from that proxy only).
"""

import os
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def uvicorn_config(app, host=None, port=None):
    import uvicorn
    return uvicorn.Config(
        app,
        host=host or os.environ.get("APP_HOST", "127.0.0.1"),
        port=int(port or os.environ.get("APP_PORT", "8000")),
        proxy_headers=False,
        server_header=False,
        access_log=False,
        timeout_keep_alive=5,
    )


def main():
    import uvicorn
    from web.app import app
    uvicorn.Server(uvicorn_config(app)).run()


if __name__ == "__main__":
    main()
