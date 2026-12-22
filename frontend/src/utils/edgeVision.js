/**
 * Optional client-edge vision offloading powered by `@mediapipe/tasks-vision`.
 *
 * Disabled by default so the base frontend bundle stays lightweight.
 * To enable in production:
 *   1. `cd frontend && npm install @mediapipe/tasks-vision`
 *   2. Set `VITE_ENABLE_EDGE_VISION=true` in `frontend/.env`
 *
 * When enabled, runs FaceLandmarker locally in WebAssembly/WebGL for instant
 * NO_FACE / MULTIPLE_FACES / head yaw / pitch down / bilateral iris gaze checks,
 * allowing Webcam.jsx to throttle authoritative server uploads to ~8s intervals.
 */

const EDGE_THRESHOLDS = {
  headYaw: 0.22,
  headPitchDownRatio: 0.67,
  gazeLeft: 0.30,
  gazeRight: 0.70,
};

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
  if (!lm || lm.length <= 263) {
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

export async function createEdgeFaceLandmarker() {
  if (import.meta.env.VITE_ENABLE_EDGE_VISION !== "true") {
    return null;
  }

  try {
    const pkgName = "@mediapipe/tasks-vision";
    const vision = await import(/* @vite-ignore */ pkgName);
    const { FilesetResolver, FaceLandmarker } = vision;
    const fileset = await FilesetResolver.forVisionTasks(
      "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@latest/wasm"
    );
    return await FaceLandmarker.createFromOptions(fileset, {
      baseOptions: {
        modelAssetPath:
          "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
        delegate: "GPU",
      },
      runningMode: "VIDEO",
      numFaces: 2,
      minFaceDetectionConfidence: 0.45,
    });
  } catch {
    return null;
  }
}
