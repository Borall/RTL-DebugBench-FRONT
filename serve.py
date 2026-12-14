"""Run the same WSGI application locally and in a container."""
import os
import logging
import secrets
import webbrowser

from waitress import create_server

from app import create_app


def main():
    host = os.getenv("RTL_HOST", "127.0.0.1")
    port = int(os.getenv("RTL_PORT", "8000"))
    local = host == "127.0.0.1"
    token = os.getenv("RTL_ADMIN_TOKEN")
    if not local and not token:
        raise SystemExit("Set RTL_ADMIN_TOKEN before serving on a network.")
    config = {"ADMIN_TOKEN": token or secrets.token_urlsafe(32)}
    app = create_app(config)
    logging.getLogger("waitress.queue").setLevel(logging.ERROR)
    server = create_server(app, host=host, port=port, max_request_body_size=32 * 1024**2)
    url = f"http://{host}:{server.effective_port}/"
    print(f"RTL-DebugBench  {url}", flush=True)
    if not token:
        print("Local reviewer token (this session only):", config["ADMIN_TOKEN"], flush=True)
    if local and os.getenv("RTL_OPEN_BROWSER", "1") == "1":
        webbrowser.open(url)
    try:
        server.run()
    finally:
        server.close()


if __name__ == "__main__":
    main()
