import cv2
import numpy as np
from deepface import DeepFace
from numpy.linalg import norm

# -----------------------------------
# MODEL CONFIG
# -----------------------------------
MODEL_NAME = "Facenet512"     # stable + accurate
DISTANCE_THRESHOLD = 0.35     # tuned for Facenet512 (strict)


# -----------------------------------
# FACE EMBEDDING
# -----------------------------------
def get_face_embedding(face_img):
    try:
        face_img = cv2.cvtColor(face_img, cv2.COLOR_BGR2RGB)

        result = DeepFace.represent(
            img_path=face_img,
            model_name="Facenet512",
            enforce_detection=False
        )

        if not result or "embedding" not in result[0]:
            return None

        return result[0]["embedding"]

    except Exception as e:
        print("❌ Face embedding error:", e)
        return None



# -----------------------------------
# DISTANCE METRICS
# -----------------------------------
def cosine_distance(vec1, vec2):
    v1 = np.array(vec1, dtype=np.float32)
    v2 = np.array(vec2, dtype=np.float32)

    if v1.shape != v2.shape or v1.size == 0:
        return 1.0

    denom = norm(v1) * norm(v2)
    if denom == 0 or not np.isfinite(denom):
        return 1.0

    dist = float(1 - np.dot(v1, v2) / denom)
    return dist if np.isfinite(dist) else 1.0


def is_face_match(ref_embedding, curr_embedding):
    """
    returns: (is_match: bool, distance: float)
    """
    distance = cosine_distance(ref_embedding, curr_embedding)
    return distance <= DISTANCE_THRESHOLD, distance
