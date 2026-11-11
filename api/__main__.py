"""``python -m api`` starts the service on http://127.0.0.1:8000."""

from __future__ import annotations

import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Start the InsightPilot web app.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    arguments = parser.parse_args()
    print(f"InsightPilot is starting. Open http://{arguments.host}:{arguments.port} in your browser.")
    uvicorn.run("api.asgi:app", host=arguments.host, port=arguments.port)


if __name__ == "__main__":
    main()
