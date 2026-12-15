"""Start the Groundwork web app:  python run.py

Opens on http://127.0.0.1:8600 by default (GROUNDWORK_HOST and GROUNDWORK_PORT change that).
Stop it with Ctrl+C before re-running the notebook: like the prototype application, it keeps the
inventory database open, and Section 9.1 of the notebook cannot rewrite an open file on Windows.
"""
import logging

import uvicorn

from backend import config

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(name)s  %(message)s", datefmt="%H:%M:%S")
    print(f"\n  Groundwork is starting on http://{config.HOST}:{config.PORT}")
    print(f"  Language model key: {'found in ' + config.key_source() if config.api_key() else 'not configured (see .env.example)'}\n")
    uvicorn.run("backend.main:app", host=config.HOST, port=config.PORT, log_level="warning")
