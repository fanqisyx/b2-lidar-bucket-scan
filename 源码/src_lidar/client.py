"""Thread-safe public API; all returned frames/status dictionaries are owned copies.

The worker retains only the newest frame. Slow consumers skip intermediate frames;
optional session recording saves every acquired frame. No automatic reconnect.
"""
from __future__ import annotations

import copy
import math
from pathlib import Path
import threading

from .core import CaptureError, Collector, Settings


class LidarClient:
    """SRC 1004/1009 reader, independent of Tkinter, Qt and file recording.

    start() connects asynchronously. wait_for_frame() raises CaptureError on worker
    failure. get_latest() never waits; inspect status to detect stale data/errors.
    recording_dir=None (default) disables all session-file writes.
    """

    def __init__(self, settings: Settings, *, recording_dir: str | Path | None = None,
                 include_raw: bool = False):
        if not isinstance(settings, Settings):
            raise TypeError("settings 必须为 src_lidar.Settings")
        self.settings = settings
        self.recording_dir = Path(recording_dir) if recording_dir is not None else None
        self.include_raw = bool(include_raw)
        self._lifecycle = threading.RLock()
        self._state_lock = threading.Lock()
        self._worker = None
        self._status = self._initial_status("idle")

    @staticmethod
    def _initial_status(state):
        return {"state": state, "error": "", "frames": 0, "session_dir": None}

    def _event(self, kind, value):
        with self._state_lock:
            if kind == "session":
                self._status["session_dir"] = value
            elif kind == "running" and self._status["state"] != "stopping":
                self._status["state"] = "running"
            elif kind == "finished":
                self._status.update(state=value["status"], error=value["error"], frames=value["frames"])

    @property
    def status(self) -> dict:
        """Owned copy: state, error, frames, session_dir. No GUI/event-loop needed."""
        with self._state_lock:
            result = dict(self._status)
            worker = self._worker
        if worker is not None:
            frame = worker.snapshot()
            if frame is not None:
                result["frames"] = frame["frame"]
        return result

    def is_alive(self) -> bool:
        worker = self._worker
        return worker is not None and worker.is_alive()

    def start(self) -> LidarClient:
        """Start asynchronously; restart is allowed after the previous worker exits."""
        with self._lifecycle:
            if self.is_alive():
                raise CaptureError("采集已启动，请先停止后再启动。")
            self.settings.validate()
            worker = Collector(self.recording_dir, self.settings, self._event)
            with self._state_lock:
                self._status = self._initial_status("connecting")
                self._worker = worker
            try:
                worker.start()
            except Exception as exc:
                with self._state_lock:
                    self._status.update(state="error", error=str(exc))
                    self._worker = None
                raise
        return self

    def _frame_copy(self, frame):
        if frame is None:
            return None
        # Do not expose the old GUI's `points` alias, which contains only sensor 1.
        keys = ("frame", "pose", "invalid", "scans", "response_format", "fusion",
                "total_points", "cycle_ms", "elapsed", "actual_hz", "demo")
        result = {key: frame[key] for key in keys}
        result.update(schema_version=1, received_utc=frame["laser"]["received_utc"],
                      pose_received_utc=frame["pose_record"]["received_utc"],
                      units={"distance": "m", "pose_angle": "rad", "laser_angle": "degree"})
        if self.include_raw:
            result["raw_responses"] = {"1004": frame["pose_record"], "1009": frame["laser"]}
        return copy.deepcopy(result)

    def get_latest(self) -> dict | None:
        """Newest frame or None; returns promptly and never mutates worker data.

        After stopping, the last frame remains readable. Check status and timestamp
        before treating it as live. Use fusion.scans[*].points for body-frame XY.
        """
        worker = self._worker
        return self._frame_copy(worker.snapshot()) if worker is not None else None

    def wait_for_frame(self, *, after_frame: int = 0, timeout: float | None = None) -> dict | None:
        """Wait for frame > after_frame. None means timeout or normal stop.

        With default after_frame=0, an already available frame returns immediately.
        Pass the previous frame number to await a newer frame. Errors raise
        CaptureError; this method does not restart the connection.
        """
        if isinstance(after_frame, bool) or not isinstance(after_frame, int) or after_frame < 0:
            raise ValueError("after_frame 必须为非负整数")
        if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                                    or not math.isfinite(timeout) or timeout < 0):
            raise ValueError("timeout 必须为非负有限秒数或 None")
        worker = self._worker
        if worker is None:
            raise CaptureError("请先调用 start() 或使用 with LidarClient(...)。")
        frame = worker.wait_for_frame(after_frame, timeout)
        if frame is None:
            with self._state_lock:
                error = self._status["error"]
            if error:
                raise CaptureError(error)
        return self._frame_copy(frame)

    def stop(self, *, wait: bool = True, timeout: float = 5.0) -> None:
        """Close the connection. GUI code may use wait=False to avoid blocking.

        With wait=True, a join timeout raises TimeoutError (no success is assumed).
        Safe to call repeatedly, including before start().
        """
        self._check_join_timeout(timeout)
        with self._lifecycle:
            worker = self._worker
            if worker is None:
                return
            if worker.is_alive():
                with self._state_lock:
                    if self._status["state"] not in ("error", "stopped"):
                        self._status["state"] = "stopping"
                worker.stop()
            if wait:
                worker.join(timeout)
                if worker.is_alive():
                    raise TimeoutError("采集线程尚未退出，请等待后重试。")

    @staticmethod
    def _check_join_timeout(timeout):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("timeout 必须为非负有限秒数")

    def wait(self, timeout: float = 5.0) -> bool:
        """Wait for worker exit without requesting stop; True means it has exited."""
        self._check_join_timeout(timeout)
        worker = self._worker
        if worker is None:
            return True
        worker.join(timeout)
        return not worker.is_alive()

    def __enter__(self) -> LidarClient:
        return self.start()

    def __exit__(self, exc_type, exc_value, traceback):
        self.stop()
