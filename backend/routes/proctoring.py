from flask import Blueprint, jsonify, request

from schemas import decode_base64_image, parse_analyze_frame
from services.proctoring_service import process_frame

proctoring_bp = Blueprint("proctoring", __name__)


@proctoring_bp.route("/analyze-frame", methods=["POST"])
def analyze_frame():
    payload = parse_analyze_frame(request.get_json(silent=True))
    frame = decode_base64_image(payload.image)
    response = process_frame(payload.attempt_id, frame)
    return jsonify(response)
