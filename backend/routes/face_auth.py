from flask import Blueprint, request, jsonify
import base64
import binascii
import cv2
import numpy as np

from proctoring.face import extract_face
from proctoring.face_auth import get_face_embedding
from db.attempts import save_face_embedding

bp = Blueprint("face_auth", __name__)


def decode_base64_image(data):
    if not isinstance(data, str) or not data.strip():
        return None
    encoded = data.split(",", 1)[1] if "," in data else data
    img_bytes = base64.b64decode(encoded, validate=True)
    np_arr = np.frombuffer(img_bytes, np.uint8)
    return cv2.imdecode(np_arr, cv2.IMREAD_COLOR)


@bp.route("/capture-face", methods=["POST"])
def capture_face():
    data = request.get_json(silent=True) or {}

    attempt_id = data.get("attempt_id")
    frame = data.get("frame") or data.get("image")

    if attempt_id is None or frame is None:
        return jsonify({
            "error": "Invalid payload: attempt_id and frame are required"
        }), 400

    try:
        attempt_id = int(attempt_id)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid attempt_id"}), 400

    try:
        image = decode_base64_image(frame)
    except (ValueError, binascii.Error, cv2.error):
        return jsonify({"error": "Invalid base64 image"}), 400

    if image is None:
        return jsonify({"error": "Failed to decode image"}), 400

    face, face_count, _ = extract_face(image)

    if face_count == 0:
        return jsonify({"error": "No face detected"}), 400

    if face_count > 1:
        return jsonify({"error": "Multiple faces detected"}), 400

    embedding = get_face_embedding(face)

    if embedding is None:
        return jsonify({
            "error": "FACE_EMBEDDING_FAILED",
            "message": "Unable to extract face features. Please adjust lighting and face the camera."
        }), 400

    save_face_embedding(attempt_id, embedding)

    return jsonify({
        "status": "FACE_REGISTERED"
    })