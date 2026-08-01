"""
Flask API server for the Gas Cylinder Inspection & Tracking system.
API-only build — no dashboard/templates. Use the separate test-ui/index.html
(or your React Native app) as the frontend against these endpoints.

Render-ready:
- CORS enabled (so the React Native app / any frontend can call it cross-origin)
- PORT read from the environment (Render assigns this dynamically)
- debug mode off (never run debug=True in production)
- served via gunicorn, not the Flask dev server (see Procfile)

Pipeline:
  Frontend (camera scan OR file upload) --> POSTs the QR image
  --> this API decodes the QR itself (OpenCV) --> extracts JSON payload
  --> computes status --> stores state --> returns result to the caller
"""

import os
import json
import threading
from datetime import datetime

import numpy as np
import cv2
from flask import Flask, request, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)  # allow requests from any origin (mobile app, browser, etc.)

lock = threading.Lock()
state = {
    "latest": None,
    "history": [],  # most recent first
    "stats": {"total": 0, "passed": 0, "failed": 0, "due": 0, "unknown": 0},
}
MAX_HISTORY = 50

qr_detector = cv2.QRCodeDetector()


DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%m/%d/%Y")

# Substrings used to *find* a relevant field in whatever JSON the QR contains,
# instead of requiring an exact hardcoded key name. Any QR schema works as
# long as some key contains one of these words.
DATE_FIELD_HINTS = ("inspection", "expiry", "expire", "valid", "due")
ID_FIELD_HINTS = ("id", "code", "serial", "number")


def find_field(data: dict, hints):
    """Return the first key in data whose name contains any of the hint substrings (case-insensitive)."""
    for key in data.keys():
        low = key.lower()
        if any(hint in low for hint in hints):
            return key
    return None


def parse_date(value):
    if not isinstance(value, str):
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None


def compute_status(data: dict) -> str:
    """
    SAFE / DUE / EXPIRED / UNKNOWN based on whatever date-like field is present
    in the QR payload (matched by name, not a fixed schema). If no date field
    can be found or parsed, status is 'unknown' rather than guessing.
    """
    date_key = find_field(data, DATE_FIELD_HINTS)
    if not date_key:
        return "unknown"

    target_date = parse_date(data.get(date_key))
    if target_date is None:
        return "unknown"

    days_left = (target_date - datetime.now()).days
    if days_left < 0:
        return "expired"
    if days_left <= 60:
        return "due"
    return "safe"


def get_identifier(data: dict):
    """Best-effort human-readable identifier for logging/display, without assuming a fixed field name."""
    id_key = find_field(data, ID_FIELD_HINTS)
    if id_key:
        return data.get(id_key)
    if data:
        return next(iter(data.values()))
    return "unknown"


def decode_qr_from_bytes(image_bytes: bytes):
    """Decode a QR code from raw image bytes using OpenCV. Returns decoded text or None."""
    npimg = np.frombuffer(image_bytes, np.uint8)
    img = cv2.imdecode(npimg, cv2.IMREAD_COLOR)
    if img is None:
        return None

    # Try direct detection first
    data, points, _ = qr_detector.detectAndDecode(img)
    if data:
        return data

    # Fallback: upscale + grayscale + threshold, helps with small/low-contrast QR crops
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    data, points, _ = qr_detector.detectAndDecode(thresh)
    return data or None


def record_scan(data: dict) -> dict:
    """Shared logic: compute status, store in state, return the entry."""
    status = compute_status(data)
    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "cylinder": data,
        "status": status,
    }
    with lock:
        state["latest"] = entry
        state["history"].insert(0, entry)
        state["history"] = state["history"][:MAX_HISTORY]
        state["stats"]["total"] += 1
        if status == "safe":
            state["stats"]["passed"] += 1
        elif status == "expired":
            state["stats"]["failed"] += 1
        elif status == "due":
            state["stats"]["due"] += 1
        else:
            state["stats"]["unknown"] += 1
    print(f"[scan] {get_identifier(data)} -> {status}")
    return entry


@app.route("/")
def index():
    # No dashboard template — this is an API-only deployment.
    return jsonify({
        "service": "Gas Cylinder Inspection API",
        "status": "running",
        "endpoints": [
            "GET  /healthz",
            "POST /api/scan",
            "POST /api/scan-qr",
            "POST /api/scan-batch",
            "GET  /api/latest",
            "GET  /api/history",
            "GET  /api/stats",
            "POST /api/reset",
        ],
    })


@app.route("/api/scan", methods=["POST"])
def receive_scan():
    """Called when the caller already has decoded cylinder JSON (e.g. scanner.py locally)."""
    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict) or not data:
        return jsonify({"error": "invalid payload, expected a non-empty JSON object"}), 400
    entry = record_scan(data)
    return jsonify({"ok": True, "status": entry["status"], "cylinder": entry["cylinder"]})


@app.route("/api/scan-qr", methods=["POST"])
def scan_qr_image():
    """
    Called directly from the UI: upload or camera-captured QR image goes here.
    Expects multipart/form-data with field name 'image'.
    The API decodes the QR itself and returns the extracted cylinder info + status.
    """
    if "image" not in request.files:
        return jsonify({"error": "no image uploaded, expected multipart field 'image'"}), 400

    file = request.files["image"]
    image_bytes = file.read()
    if not image_bytes:
        return jsonify({"error": "uploaded image is empty"}), 400

    qr_text = decode_qr_from_bytes(image_bytes)
    if not qr_text:
        return jsonify({"error": "no QR code detected in image"}), 422

    try:
        data = json.loads(qr_text)
    except json.JSONDecodeError:
        return jsonify({"error": "QR code did not contain valid JSON", "raw": qr_text}), 422

    if not isinstance(data, dict) or not data:
        return jsonify({"error": "QR JSON was empty or not an object", "raw": data}), 400

    entry = record_scan(data)
    return jsonify({"ok": True, "status": entry["status"], "cylinder": entry["cylinder"], "time": entry["time"]})


@app.route("/api/scan-batch", methods=["POST"])
def scan_qr_batch():
    """
    Called when the UI uploads a whole folder / multiple images at once.
    Expects multipart/form-data with multiple files under field name 'images'.
    Decodes each one independently and returns a per-file result list,
    so one bad/unreadable image doesn't fail the whole batch.
    """
    files = request.files.getlist("images")
    if not files:
        return jsonify({"error": "no images uploaded, expected multipart field 'images'"}), 400

    results = []
    for file in files:
        filename = file.filename or "unknown"
        image_bytes = file.read()
        if not image_bytes:
            results.append({"filename": filename, "ok": False, "error": "empty file"})
            continue

        qr_text = decode_qr_from_bytes(image_bytes)
        if not qr_text:
            results.append({"filename": filename, "ok": False, "error": "no QR code detected"})
            continue

        try:
            data = json.loads(qr_text)
        except json.JSONDecodeError:
            results.append({"filename": filename, "ok": False, "error": "QR did not contain valid JSON", "raw": qr_text})
            continue

        if not isinstance(data, dict) or not data:
            results.append({"filename": filename, "ok": False, "error": "QR JSON was empty or not an object", "raw": data})
            continue

        entry = record_scan(data)
        results.append({
            "filename": filename,
            "ok": True,
            "status": entry["status"],
            "cylinder": entry["cylinder"],
            "time": entry["time"],
        })

    return jsonify({
        "ok": True,
        "total": len(files),
        "succeeded": sum(1 for r in results if r["ok"]),
        "failed": sum(1 for r in results if not r["ok"]),
        "results": results,
    })


@app.route("/api/latest")
def get_latest():
    with lock:
        return jsonify(state["latest"])


@app.route("/api/history")
def get_history():
    with lock:
        return jsonify(state["history"])


@app.route("/api/stats")
def get_stats():
    with lock:
        return jsonify(state["stats"])


@app.route("/api/reset", methods=["POST"])
def reset():
    with lock:
        state["latest"] = None
        state["history"] = []
        state["stats"] = {"total": 0, "passed": 0, "failed": 0, "due": 0, "unknown": 0}
    return jsonify({"ok": True})


@app.route("/healthz")
def healthz():
    # Render (and most hosts) can hit this to confirm the service is alive.
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    # Local dev only. On Render, gunicorn imports `app` directly (see Procfile)
    # and this block never runs.
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True, threaded=True)
