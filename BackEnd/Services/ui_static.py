"""Desktop UI static serving for FinSage.

Serves the frontEnd HTML UI (signin.html, dashboard.html and their assets)
from the same Flask process that serves the API, giving the desktop shell a
single origin (http://127.0.0.1:5000) exactly like the production deployment.

Integration - one import + one registration in api_server.py:

    from BackEnd.Services.ui_static import desktop_ui_bp
    app.register_blueprint(desktop_ui_bp)

The UI folder defaults to <repo>/frontEnd and can be overridden with the
FINSAGE_UI_DIR environment variable (the Stage 2 sidecar build uses this).
"""

import os
from pathlib import Path

from flask import Blueprint, abort, send_from_directory

_DEFAULT_UI_DIR = Path(__file__).resolve().parents[2] / "frontEnd"
_UI_DIR = Path(os.getenv("FINSAGE_UI_DIR", str(_DEFAULT_UI_DIR))).resolve()

desktop_ui_bp = Blueprint("desktop_ui", __name__, static_folder=None)


@desktop_ui_bp.route("/<path:filename>")
def ui_file(filename: str):
    """Serve UI pages and assets (signin.html, dashboard.html, css, js...)."""
    parts = filename.replace("\\", "/").split("/")
    if "node_modules" in parts or any(p.startswith(".") for p in parts):
        abort(404)
    return send_from_directory(_UI_DIR, filename)
