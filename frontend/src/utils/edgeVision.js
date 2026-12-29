/**
 * Optional client-edge vision offloading powered by MediaPipe Tasks Vision.
 *
 * Disabled by default so the base frontend bundle stays lightweight.
 * To enable in production:
 *   Set `VITE_ENABLE_EDGE_VISION=true` in `frontend/.env`
 *
 * When enabled, loads `@mediapipe/tasks-vision@0.10.18` directly from its
 * pinned browser ESM bundle and runs FaceLandmarker locally in WebAssembly/WebGL
 * for instant NO_FACE / MULTIPLE_FACES / head yaw / pitch down / bilateral iris
 * gaze checks, allowing Webcam.jsx to throttle authoritative server uploads.
 */

export const MEDIAPIPE_VISION_VERSION = "0.10.18";
export const MEDIAPIPE_VISION_ESM_URL = `https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@${MEDIAPIPE_VISION_VERSION}/vision_bundle.mjs`;
export const MEDIAPIPE_WASM_URL = `https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@${MEDIAPIPE_VISION_VERSION}/wasm`;
export const FACE_LANDMARKER_MODEL_URL =
  "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";

const EDGE_THRESHOLDS = {
  headYaw: 0.22,
  headPitchDownRatio: 0.67,
  gazeLeft: 0.3,
  gazeRight: 0.7,
};

let lastEdgeVisionStatus = "disabled";

export function getEdgeVisionStatus() {
  return lastEdgeVisionStatus;
}

function singleEyeRatio(landmarks, outerIdx, innerIdx, irisIdx) {
  const a = landmarks[outerIdx]?.x;
  const b = landmarks[innerIdx]?.x;
  const iris = landmarks[irisIdx]?.x;
  if (a === undefined || b === undefined || iris === undefined) return null;
  const left = Math.min(a, b);
  const right = Math.max(a, b);
  const width = right - left;
  if (width <= 1e-4) return null;
  return (iris - left) / width;
}

export function classifyEdgeLandmarks(faceLandmarks = [], thresholds = EDGE_THRESHOLDS) {
  if (!Array.isArray(faceLandmarks) || faceLandmarks.length === 0) {
    return { faces: 0, event: "NO_FACE", anomaly: true };
  }
  if (faceLandmarks.length > 1) {
    return { faces: faceLandmarks.length, event: "MULTIPLE_FACES", anomaly: true };
  }

  const lm = faceLandmarks[0];
  if (!lm || lm.length <= 454) {
    return { faces: 1, event: null, anomaly: false };
  }

  // Head yaw
  const faceWidth = lm[454].x - lm[234].x;
  if (faceWidth > 1e-4) {
    const offset = (lm[1].x - (lm[234].x + lm[454].x) / 2) / faceWidth;
    if (offset > thresholds.headYaw) return { faces: 1, event: "LOOKING_LEFT", anomaly: true };
    if (offset < -thresholds.headYaw) return { faces: 1, event: "LOOKING_RIGHT", anomaly: true };
  }

  // Head pitch down
  const eyeMidY = (lm[33].y + lm[263].y) / 2;
  const faceHeight = lm[152].y - eyeMidY;
  if (faceHeight > 1e-4) {
    const ratio = (lm[1].y - eyeMidY) / faceHeight;
    if (ratio >= thresholds.headPitchDownRatio) {
      return { faces: 1, event: "LOOKING_DOWN", anomaly: true };
    }
  }

  // Bilateral iris gaze
  const ratios = [];
  if (lm.length > 468) {
    const left = singleEyeRatio(lm, 33, 133, 468);
    if (left !== null) ratios.push(left);
  }
  if (lm.length > 473) {
    const right = singleEyeRatio(lm, 362, 263, 473);
    if (right !== null) ratios.push(right);
  }
  if (ratios.length > 0) {
    const avg = ratios.reduce((acc, r) => acc + r, 0) / ratios.length;
    if (avg < thresholds.gazeLeft) return { faces: 1, event: "GAZE_LEFT", anomaly: true };
    if (avg > thresholds.gazeRight) return { faces: 1, event: "GAZE_RIGHT", anomaly: true };
  }

  return { faces: 1, event: null, anomaly: false };
}

/**
 * Decide whether the next edge cycle should send a lightweight `edge_heartbeat`
 * or a full JPEG frame to `/analyze-frame`.
 *
 * - Any edge anomaly triggers an immediate `full` server check and resets the counter.
 * - Clean frames send `edge_heartbeat` for intermediate cycles and `full` every
 *   `fullEveryNCycles` (default 4) for authoritative server-side YOLO phone & DeepFace checks.
 */
export function decideEdgeUploadMode(signal, cleanCycleCount = 0, fullEveryNCycles = 4) {
  if (signal?.anomaly) {
    return { mode: "full", nextCleanCycleCount: 0 };
  }
  const nextCount = Number(cleanCycleCount || 0) + 1;
  if (nextCount >= fullEveryNCycles) {
    return { mode: "full", nextCleanCycleCount: 0 };
  }
  return { mode: "edge_heartbeat", nextCleanCycleCount: nextCount };
}

async function initLandmarkerWithDelegate(FaceLandmarker, fileset, delegate) {
  return FaceLandmarker.createFromOptions(fileset, {
    baseOptions: {
      modelAssetPath: FACE_LANDMARKER_MODEL_URL,
      delegate,
    },
    runningMode: "VIDEO",
    numFaces: 2,
    minFaceDetectionConfidence: 0.45,
  });
}

export async function createEdgeFaceLandmarker({ onStatusChange } = {}) {
  if (import.meta.env.VITE_ENABLE_EDGE_VISION !== "true") {
    lastEdgeVisionStatus = "disabled";
    onStatusChange?.("disabled");
    return { landmarker: null, status: "disabled", error: null };
  }

  try {
    const vision = await import(/* @vite-ignore */ MEDIAPIPE_VISION_ESM_URL);
    const { FilesetResolver, FaceLandmarker } = vision || {};
    if (!FilesetResolver || !FaceLandmarker) {
      throw new Error("MediaPipe tasks-vision bundle did not export FilesetResolver/FaceLandmarker.");
    }

    const fileset = await FilesetResolver.forVisionTasks(MEDIAPIPE_WASM_URL);
    let landmarker = null;
    try {
      landmarker = await initLandmarkerWithDelegate(FaceLandmarker, fileset, "GPU");
    } catch (gpuErr) {
      console.warn(
        "[EdgeVision] GPU delegate initialization failed; retrying with CPU delegate:",
        gpuErr
      );
      landmarker = await initLandmarkerWithDelegate(FaceLandmarker, fileset, "CPU");
    }

    lastEdgeVisionStatus = "active";
    onStatusChange?.("active");
    return { landmarker, status: "active", error: null };
  } catch (err) {
    console.warn(
      "[EdgeVision] MediaPipe FaceLandmarker unavailable; falling back to server-side vision:",
      err
    );
    lastEdgeVisionStatus = "unavailable";
    onStatusChange?.("unavailable");
    return { landmarker: null, status: "unavailable", error: err };
  }
}
