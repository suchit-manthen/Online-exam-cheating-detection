/**
 * SecureExam Proctoring-as-a-Service Embeddable Browser SDK v1.0.0
 * Zero-dependency UMD/IIFE bundle exposing window.SecureExamProctor.
 *
 * Usage:
 *   <script src="https://api.example.com/sdk/secureexam-proctor.js"></script>
 *   <script>
 *     SecureExamProctor.start({
 *       apiBaseUrl: "https://api.example.com",
 *       sessionToken: "<partner-issued-jwt>",
 *       attemptId: 42,
 *       intervalMs: 1500,
 *       enableLockdown: true,
 *       onWarning: (evt) => console.warn(evt),
 *       onTerminated: (evt) => console.error(evt),
 *       onStatus: (state) => console.log(state),
 *       onError: (err) => console.error(err)
 *     });
 *   </script>
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.SecureExamProctor = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : typeof window !== "undefined" ? window : this, function () {
  "use strict";

  var SDK_VERSION = "1.0.0";
  var DEFAULT_INTERVAL_MS = 1500;
  var MIN_INTERVAL_MS = 500;
  var UI_ACTIVE_WINDOW_MS = 3000;
  var LIVENESS_FRAME_COUNT = 3;
  var LIVENESS_FRAME_DELAY_MS = 280;
  var CANVAS_WIDTH = 480;
  var CANVAS_HEIGHT = 360;
  var JPEG_QUALITY = 0.72;

  var _state = _createInitialState();
  var _config = null;
  var _stream = null;
  var _videoEl = null;
  var _ownsVideoEl = false;
  var _canvasEl = null;
  var _intervalId = null;
  var _inFlight = false;
  var _lastActivityTs = 0;
  var _wasFullscreen = false;
  var _listeners = [];

  function _createInitialState() {
    return {
      version: SDK_VERSION,
      running: false,
      initialized: false,
      attemptId: null,
      status: "IDLE",
      cheatingScore: 0,
      framesAnalyzed: 0,
      faceRegistered: false,
      livenessVerified: false,
      lastWarning: null,
      terminationReason: null,
      lastError: null,
      startedAt: null,
    };
  }

  function _cloneState() {
    return {
      version: _state.version,
      running: _state.running,
      initialized: _state.initialized,
      attemptId: _state.attemptId,
      status: _state.status,
      cheatingScore: _state.cheatingScore,
      framesAnalyzed: _state.framesAnalyzed,
      faceRegistered: _state.faceRegistered,
      livenessVerified: _state.livenessVerified,
      lastWarning: _state.lastWarning,
      terminationReason: _state.terminationReason,
      lastError: _state.lastError,
      startedAt: _state.startedAt,
    };
  }

  function _safeInvoke(fn, arg) {
    if (typeof fn !== "function") return;
    try {
      fn(arg);
    } catch (_err) {
      // Never let host callback exceptions break proctoring telemetry
    }
  }

  function _emitStatus() {
    if (_config) {
      _safeInvoke(_config.onStatus, _cloneState());
    }
  }

  function _emitError(err) {
    var message = err && err.message ? err.message : String(err || "Unknown proctoring error");
    _state.lastError = message;
    if (_config) {
      _safeInvoke(_config.onError, err instanceof Error ? err : new Error(message));
    }
    _emitStatus();
  }

  function _sleep(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, ms);
    });
  }

  function _addListener(target, eventName, handler, options) {
    if (!target || typeof target.addEventListener !== "function") return;
    target.addEventListener(eventName, handler, options);
    _listeners.push({ target: target, eventName: eventName, handler: handler, options: options });
  }

  function _removeAllListeners() {
    while (_listeners.length > 0) {
      var item = _listeners.pop();
      try {
        item.target.removeEventListener(item.eventName, item.handler, item.options);
      } catch (_err) {
        // Ignore teardown errors
      }
    }
  }

  function _apiPost(path, payload) {
    if (!_config) {
      return Promise.reject(new Error("SecureExamProctor is not configured"));
    }
    var url = _config.apiBaseUrl + path;
    return fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + _config.sessionToken,
      },
      body: JSON.stringify(payload),
    }).then(function (res) {
      return res
        .json()
        .catch(function () {
          return {};
        })
        .then(function (data) {
          return { ok: res.ok, status: res.status, data: data };
        });
    });
  }

  function _captureDataUrl() {
    if (!_videoEl || !_canvasEl) return null;
    if (_videoEl.readyState < 2) return null;
    var vw = _videoEl.videoWidth || CANVAS_WIDTH;
    var vh = _videoEl.videoHeight || CANVAS_HEIGHT;
    var scale = Math.min(1, CANVAS_WIDTH / vw, CANVAS_HEIGHT / vh);
    var w = Math.max(160, Math.round(vw * scale));
    var h = Math.max(120, Math.round(vh * scale));
    _canvasEl.width = w;
    _canvasEl.height = h;
    var ctx = _canvasEl.getContext("2d");
    if (!ctx) return null;
    ctx.drawImage(_videoEl, 0, 0, w, h);
    return _canvasEl.toDataURL("image/jpeg", JPEG_QUALITY);
  }

  function _handleServerEvaluation(result, sourceEvent) {
    if (!result || typeof result !== "object") return;

    if (typeof result.cheating_score === "number") {
      _state.cheatingScore = result.cheating_score;
    }

    if (result.warning) {
      _state.lastWarning = result.warning;
      if (_config) {
        _safeInvoke(_config.onWarning, {
          warning: result.warning,
          event: result.confirmed_event || result.active_event || sourceEvent || null,
          cheatingScore: _state.cheatingScore,
          raw: result,
        });
      }
    }

    if (result.status === "TERMINATED") {
      _state.status = "TERMINATED";
      _state.terminationReason =
        result.termination_reason || "Exam session terminated due to integrity violation.";
      var termPayload = {
        status: "TERMINATED",
        reason: _state.terminationReason,
        cheatingScore: _state.cheatingScore,
        raw: result,
      };
      var cb = _config ? _config.onTerminated : null;
      stop();
      _safeInvoke(cb, termPayload);
      return;
    }

    if (result.status === "COMPLETED" || result.status === "FLAGGED") {
      _state.status = result.status;
      stop();
      return;
    }

    _emitStatus();
  }

  function _logFrontendEvent(eventType) {
    if (!_state.running || !_config) return Promise.resolve(null);
    return _apiPost("/log-event", {
      attempt_id: _config.attemptId,
      event: eventType,
    })
      .then(function (resp) {
        if (!resp.ok) {
          var errMsg =
            (resp.data && resp.data.error && resp.data.error.message) ||
            "Failed to log event (" + resp.status + ")";
          _emitError(new Error(errMsg));
          return null;
        }
        _handleServerEvaluation(resp.data, eventType);
        return resp.data;
      })
      .catch(function (err) {
        _emitError(err);
        return null;
      });
  }

  function _analyzeCurrentFrame() {
    if (!_state.running || !_config || _inFlight) return;
    var image = _captureDataUrl();
    if (!image) return;

    _inFlight = true;
    var uiActive = Date.now() - _lastActivityTs <= UI_ACTIVE_WINDOW_MS;

    _apiPost("/analyze-frame", {
      attempt_id: _config.attemptId,
      image: image,
      ui_active: uiActive,
    })
      .then(function (resp) {
        _inFlight = false;
        if (!resp.ok) {
          var errMsg =
            (resp.data && resp.data.error && resp.data.error.message) ||
            "Frame analysis failed (" + resp.status + ")";
          _emitError(new Error(errMsg));
          return;
        }
        _state.framesAnalyzed += 1;
        _handleServerEvaluation(resp.data, "ANALYZE_FRAME");
      })
      .catch(function (err) {
        _inFlight = false;
        _emitError(err);
      });
  }

  function _performLivenessCheckIn() {
    var frames = [];
    var chain = Promise.resolve();

    for (var i = 0; i < LIVENESS_FRAME_COUNT; i += 1) {
      chain = chain
        .then(function () {
          var shot = _captureDataUrl();
          if (shot) frames.push(shot);
          return _sleep(LIVENESS_FRAME_DELAY_MS);
        });
    }

    return chain.then(function () {
      if (frames.length === 0) {
        throw new Error("Unable to capture webcam frames for identity check-in.");
      }
      return _apiPost("/capture-face", {
        attempt_id: _config.attemptId,
        frame: frames[0],
        frames: frames,
      }).then(function (resp) {
        if (resp.ok) {
          _state.faceRegistered = true;
          _state.livenessVerified = Boolean(
            resp.data && resp.data.liveness && resp.data.liveness.passed
          );
          return resp.data;
        }
        var errCode = resp.data && resp.data.error && resp.data.error.code;
        if (resp.status === 409 && errCode === "FACE_ALREADY_REGISTERED") {
          _state.faceRegistered = true;
          return resp.data;
        }
        var errMsg =
          (resp.data && resp.data.error && resp.data.error.message) ||
          "Face identity check-in failed (" + resp.status + ")";
        throw new Error(errMsg);
      });
    });
  }

  function _attachActivityListeners() {
    var markActive = function () {
      _lastActivityTs = Date.now();
    };
    _lastActivityTs = Date.now();
    _addListener(document, "mousemove", markActive, { passive: true });
    _addListener(document, "keydown", markActive, { passive: true });
    _addListener(document, "pointerdown", markActive, { passive: true });
    _addListener(window, "scroll", markActive, { passive: true });
  }

  function _attachLockdownListeners() {
    _wasFullscreen = Boolean(document.fullscreenElement);

    _addListener(document, "visibilitychange", function () {
      if (document.hidden) {
        _logFrontendEvent("TAB_SWITCH");
      }
    });

    _addListener(window, "blur", function () {
      _logFrontendEvent("WINDOW_BLUR");
    });

    _addListener(document, "copy", function () {
      _logFrontendEvent("COPY_ATTEMPT");
    });

    _addListener(document, "paste", function () {
      _logFrontendEvent("PASTE_ATTEMPT");
    });

    _addListener(document, "contextmenu", function (e) {
      if (e && typeof e.preventDefault === "function") {
        e.preventDefault();
      }
      _logFrontendEvent("RIGHT_CLICK_ATTEMPT");
    });

    _addListener(document, "fullscreenchange", function () {
      var isFs = Boolean(document.fullscreenElement);
      if (_wasFullscreen && !isFs) {
        _logFrontendEvent("FULLSCREEN_EXIT_WARNING");
      }
      _wasFullscreen = isFs;
    });
  }

  function _setupWebcam(existingVideoEl) {
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices ||
      typeof navigator.mediaDevices.getUserMedia !== "function"
    ) {
      return Promise.reject(new Error("Webcam API (navigator.mediaDevices.getUserMedia) is unavailable."));
    }

    return navigator.mediaDevices
      .getUserMedia({
        video: {
          width: { ideal: 640 },
          height: { ideal: 480 },
          facingMode: "user",
        },
        audio: false,
      })
      .then(function (stream) {
        _stream = stream;
        var tracks = stream.getVideoTracks ? stream.getVideoTracks() : [];
        for (var i = 0; i < tracks.length; i += 1) {
          _addListener(tracks[i], "ended", function () {
            if (_state.running) {
              _logFrontendEvent("CAMERA_DISCONNECTED");
              _emitError(new Error("Webcam stream disconnected during exam session."));
            }
          });
        }

        if (existingVideoEl) {
          _videoEl = existingVideoEl;
          _ownsVideoEl = false;
        } else {
          _videoEl = document.createElement("video");
          _videoEl.setAttribute("playsinline", "true");
          _videoEl.muted = true;
          _videoEl.style.position = "fixed";
          _videoEl.style.width = "1px";
          _videoEl.style.height = "1px";
          _videoEl.style.opacity = "0";
          _videoEl.style.pointerEvents = "none";
          _videoEl.style.left = "-9999px";
          if (document.body) {
            document.body.appendChild(_videoEl);
          }
          _ownsVideoEl = true;
        }

        _videoEl.srcObject = stream;
        _canvasEl = document.createElement("canvas");

        return new Promise(function (resolve, reject) {
          var settled = false;
          var onReady = function () {
            if (settled) return;
            settled = true;
            var playPromise = _videoEl.play ? _videoEl.play() : null;
            if (playPromise && typeof playPromise.then === "function") {
              playPromise.then(resolve).catch(resolve);
            } else {
              resolve();
            }
          };
          var onFail = function () {
            if (settled) return;
            settled = true;
            reject(new Error("Failed to initialize webcam video stream."));
          };
          _videoEl.onloadedmetadata = onReady;
          _videoEl.onerror = onFail;
          if (_videoEl.readyState >= 2) {
            onReady();
          }
        });
      });
  }

  /**
   * Start proctoring for a partner-created session.
   */
  function start(options) {
    if (!options || typeof options !== "object") {
      return Promise.reject(new Error("SecureExamProctor.start requires an options object."));
    }

    var apiBaseUrl = String(options.apiBaseUrl || "").trim().replace(/\/+$/, "");
    var sessionToken = String(options.sessionToken || "").trim();
    var attemptId = Number(options.attemptId);

    if (!apiBaseUrl) {
      return Promise.reject(new Error("apiBaseUrl is required."));
    }
    if (!sessionToken) {
      return Promise.reject(new Error("sessionToken is required."));
    }
    if (!Number.isInteger(attemptId) || attemptId <= 0) {
      return Promise.reject(new Error("attemptId must be a positive integer."));
    }

    if (_state.running) {
      stop();
    }

    var intervalMs = Math.max(
      MIN_INTERVAL_MS,
      Number(options.intervalMs || DEFAULT_INTERVAL_MS) || DEFAULT_INTERVAL_MS
    );
    var enableLockdown = options.enableLockdown !== false;
    var captureLiveness = options.captureLiveness !== false;

    _config = {
      apiBaseUrl: apiBaseUrl,
      sessionToken: sessionToken,
      attemptId: attemptId,
      intervalMs: intervalMs,
      enableLockdown: enableLockdown,
      captureLiveness: captureLiveness,
      onWarning: options.onWarning,
      onTerminated: options.onTerminated,
      onStatus: options.onStatus,
      onError: options.onError,
    };

    _state = _createInitialState();
    _state.attemptId = attemptId;
    _state.status = "INITIALIZING";
    _emitStatus();

    return _setupWebcam(options.videoElement || null)
      .then(function () {
        if (captureLiveness) {
          return _performLivenessCheckIn();
        }
        return null;
      })
      .then(function () {
        _state.initialized = true;
        _state.running = true;
        _state.status = "ONGOING";
        _state.startedAt = new Date().toISOString();

        _attachActivityListeners();
        if (enableLockdown) {
          _attachLockdownListeners();
        }

        _intervalId = setInterval(_analyzeCurrentFrame, intervalMs);
        _emitStatus();
        return _cloneState();
      })
      .catch(function (err) {
        _emitError(err);
        stop();
        throw err;
      });
  }

  /**
   * Stop proctoring, release webcam tracks, and remove all DOM/window listeners.
   */
  function stop() {
    if (_intervalId !== null) {
      clearInterval(_intervalId);
      _intervalId = null;
    }
    _inFlight = false;
    _removeAllListeners();

    if (_stream) {
      try {
        var tracks = _stream.getTracks ? _stream.getTracks() : [];
        for (var i = 0; i < tracks.length; i += 1) {
          tracks[i].stop();
        }
      } catch (_err) {
        // Ignore stream cleanup errors
      }
      _stream = null;
    }

    if (_videoEl) {
      try {
        _videoEl.srcObject = null;
        if (_ownsVideoEl && _videoEl.parentNode) {
          _videoEl.parentNode.removeChild(_videoEl);
        }
      } catch (_err) {
        // Ignore DOM cleanup errors
      }
      _videoEl = null;
      _ownsVideoEl = false;
    }

    _canvasEl = null;
    _state.running = false;
    if (_state.status === "ONGOING" || _state.status === "INITIALIZING") {
      _state.status = "STOPPED";
    }
    _emitStatus();
    return _cloneState();
  }

  /**
   * Finalize the remote exam attempt via POST /end-exam and stop proctoring.
   */
  function endSession(answers) {
    if (!_config) {
      return Promise.reject(new Error("SecureExamProctor has no active session."));
    }
    var cfg = _config;
    stop();
    return fetch(cfg.apiBaseUrl + "/end-exam", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + cfg.sessionToken,
      },
      body: JSON.stringify({
        attempt_id: cfg.attemptId,
        answers: answers && typeof answers === "object" ? answers : {},
      }),
    }).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok) {
          throw new Error(
            (data && data.error && data.error.message) ||
              "Failed to finalize session (" + res.status + ")"
          );
        }
        _state.status = data.status || "COMPLETED";
        return data;
      });
    });
  }

  function getState() {
    return _cloneState();
  }

  return {
    version: SDK_VERSION,
    start: start,
    stop: stop,
    endSession: endSession,
    getState: getState,
  };
});
