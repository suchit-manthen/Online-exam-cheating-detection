from flask import g, jsonify


def api_error(status_code, code, message):
    """Return a consistent JSON error payload with request_id."""
    return jsonify({
        "error": {
            "code": code,
            "message": message,
            "request_id": getattr(g, "request_id", None),
        }
    }), status_code
