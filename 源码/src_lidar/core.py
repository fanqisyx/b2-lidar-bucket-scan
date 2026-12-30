"""SRC 1004/1009 capture with legacy XY and current multi-laser polar responses."""
from __future__ import annotations

import base64
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import ipaddress
import io
import json
import math
from pathlib import Path
import select
import socket
import struct
import threading
import time
from .geometry import build_fusion

HEADER = struct.Struct("!BBHIH6s")
MAX_BODY = 32 * 1024 * 1024


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Cancelled(Exception):
    pass


class CaptureError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    ip: str = ""
    port: int = 19204
    hz: float = 5.0
    step: int = 1
    timeout: float = 3.0
    save_points: bool = True
    demo: bool = False
    mirror_angles: bool = False
    raw_only: bool = False

    def validate(self):
        if not self.demo:
            try:
                ipaddress.IPv4Address(self.ip)
            except ValueError as exc:
                raise CaptureError("请输入现场 SRC 的有效 IPv4 地址。") from exc
        if not 1 <= self.port <= 65535:
            raise CaptureError("端口应为 1～65535。")
        if not math.isfinite(self.hz) or not .2 <= self.hz <= 10:
            raise CaptureError("采集频率应为 0.2～10 Hz。")
        if not 1 <= self.step <= 100:
            raise CaptureError("采样步长应为 1～100。")
        if not math.isfinite(self.timeout) or not .5 <= self.timeout <= 30:
            raise CaptureError("请求超时应为 0.5～30 秒。")
        if not isinstance(self.mirror_angles, bool):
            raise CaptureError("角度镜像设置应为布尔值。")


def request_bytes(api, sequence, body=None):
    if api not in (1004, 1009):
        raise CaptureError("仅允许查询位姿 1004 与激光点 1009。")
    payload = b"" if body is None else json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return HEADER.pack(0x5A, 1, sequence, len(payload), api, b"\0" * 6) + payload


class TcpSource:
    def __init__(self, settings, stop):
        self.settings, self.stop = settings, stop
        self.sock = None
        self.sequence = 0
        self.lock = threading.Lock()

    def open(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        with self.lock:
            self.sock = sock
        if self.stop.is_set():
            raise Cancelled()
        sock.setblocking(False)
        sock.connect_ex((self.settings.ip, self.settings.port))
        deadline = time.monotonic() + self.settings.timeout
        while True:
            if self.stop.is_set():
                raise Cancelled()
            if time.monotonic() >= deadline:
                raise CaptureError("连接超时，请检查 SRC 地址、端口和网络。")
            _, writable, errors = select.select([], [sock], [sock], .05)
            if writable or errors:
                error = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if error:
                    raise OSError(error, f"无法连接 {self.settings.ip}:{self.settings.port}")
                break
        sock.settimeout(.2)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def close(self):
        with self.lock:
            sock, self.sock = self.sock, None
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    def _receive(self, size, deadline):
        parts = bytearray()
        sock = self.sock
        while len(parts) < size:
            if self.stop.is_set():
                raise Cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CaptureError("响应超时，未收到完整 TCP 报文。")
            sock.settimeout(min(.2, remaining))
            try:
                part = sock.recv(size - len(parts))
            except socket.timeout:
                continue
            if not part:
                raise CaptureError("SRC 已断开连接，或响应报文不完整。")
            parts.extend(part)
        return bytes(parts)

    def query(self, api, body=None):
        self.sequence = (self.sequence + 1) % 65536
        seq = self.sequence
        started = time.monotonic()
        deadline = started + self.settings.timeout
        packet = request_bytes(api, seq, body)
        if self.stop.is_set():
            raise Cancelled()
        self.sock.settimeout(self.settings.timeout)
        self.sock.sendall(packet)
        header = self._receive(HEADER.size, deadline)
        sync, version, response_seq, length, response_api, reserved = HEADER.unpack(header)
        if length > MAX_BODY:
            raise CaptureError(f"响应长度 {length} 超过本软件 32 MiB 限制。")
        payload = self._receive(length, deadline)
        record = {
            "received_utc": utc_now(), "request_api": api, "request_sequence": seq,
            "request_body": body, "response_api": response_api, "response_sequence": response_seq,
            "header_hex": header.hex(" "), "body_bytes": length,
            "roundtrip_ms": round((time.monotonic() - started) * 1000, 3),
        }
        try:
            record["data"] = json.loads(payload.decode("utf-8"), parse_constant=lambda token: token) if payload else None
            # Preserve exact bytes as well as parsed data for firmware troubleshooting.
            record["body_utf8"] = payload.decode("utf-8")
        except (UnicodeError, json.JSONDecodeError) as exc:
            record["body_base64"] = base64.b64encode(payload).decode("ascii")
            record["decode_error"] = str(exc)
        problems = []
        if sync != 0x5A or version != 1:
            problems.append("协议头与公开旧版不一致")
        if response_seq != seq:
            problems.append("响应序号不匹配")
        if response_api != api + 10000:
            problems.append(f"API {api} 返回编号 {response_api}，预期 {api + 10000}")
        if "decode_error" in record:
            problems.append("返回内容不是有效 UTF-8 JSON")
        data = record.get("data")
        if not isinstance(data, dict):
            problems.append("返回 JSON 应为对象")
        elif data.get("ret_code", 0) != 0:
            problems.append(f"ret_code={data.get('ret_code')}，{data.get('err_msg', '')}")
        record["protocol_error"] = "；".join(problems)
        return record


class DemoSource:
    def __init__(self, settings, stop):
        self.settings, self.stop, self.started, self.sequence = settings, stop, time.monotonic(), 0

    def open(self):
        pass

    def close(self):
        pass

    def query(self, api, body=None):
        self.sequence += 1
        t = time.monotonic() - self.started
        pose = {"x": .6 * math.sin(t / 5), "y": .4 * math.cos(t / 6), "angle": .15 * math.sin(t / 4), "confidence": .98}
        if api == 1004:
            data = pose
        else:
            lasers = []
            cx, cy = 2.5 * math.sin(t / 3), 1.4
            timestamp = time.monotonic_ns()
            rc, rs = math.cos(pose["angle"]), math.sin(pose["angle"])
            for sensor_index, (lx, ly, yaw) in enumerate([(.32, .27, 45), (-.32, -.27, -135)]):
                sx, sy = pose["x"] + rc*lx-rs*ly, pose["y"] + rs*lx+rc*ly
                beams = []
                for i in range(0, 480, self.settings.step):
                    angle_deg = -120 + i*.5
                    angle = math.radians(angle_deg+yaw) + pose["angle"]
                    dx, dy = math.cos(angle), math.sin(angle)
                    distances = [(6-sx)/dx if dx>1e-9 else (-6-sx)/dx if dx<-1e-9 else 1e10,
                                 (4-sy)/dy if dy>1e-9 else (-4-sy)/dy if dy<-1e-9 else 1e10]
                    r = min(distances)
                    ox, oy = sx-cx, sy-cy
                    b = ox*dx + oy*dy
                    disc = b*b - (ox*ox+oy*oy-.45**2)
                    if disc >= 0 and -b-math.sqrt(disc)>0:
                        r = min(r, -b-math.sqrt(disc))
                    beams.append({"angle": angle_deg, "dist": round(r, 5), "rssi": 50, "valid": True})
                lasers.append({"beams": beams, "device_info": {"device_name": f"laser{sensor_index+1}", "min_range": .001, "max_range": 40},
                               "header": {"data_nsec": str(timestamp-sensor_index*18_000_000)},
                               "install_info": {"x": lx, "y": ly, "yaw": yaw, "upside": True}, "use_forLoc": sensor_index==0})
            data = {"lasers": lasers}
        return {"received_utc": utc_now(), "request_api": api, "request_sequence": self.sequence,
                "response_api": api + 10000, "response_sequence": self.sequence, "request_body": body,
                "roundtrip_ms": 0.0, "data": data, "protocol_error": "", "demo": True}


class RollingFile:
    """Rotate at complete JSON lines/CSV rows. CSV parts repeat their header."""
    def __init__(self, folder, stem, suffix, header=None, limit=64 * 1024 * 1024):
        self.folder, self.stem, self.suffix, self.header, self.limit = folder, stem, suffix, header, limit
        self.number, self.size, self.stream = 0, 0, None
        self.writer = csv.writer(self, lineterminator="\n") if header else None
        self._rotate()

    def _rotate(self):
        if self.stream:
            self.stream.flush()
            self.stream.close()
        self.number += 1
        self.stream = (self.folder / f"{self.stem}_{self.number:04d}.{self.suffix}").open("xb")
        self.size = 0
        if self.header:
            self.stream.write(b"\xef\xbb\xbf")
            self.size = 3
            buffer = io.StringIO(newline="")
            csv.writer(buffer, lineterminator="\n").writerow(self.header)
            encoded = buffer.getvalue().encode("utf-8")
            self.stream.write(encoded)
            self.size += len(encoded)

    def write(self, value):
        encoded = value.encode("utf-8")
        if self.size and self.size + len(encoded) > self.limit:
            self._rotate()
        self.stream.write(encoded)
        self.size += len(encoded)
        return len(value)

    def flush(self):
        self.stream.flush()

    def close(self):
        if self.stream:
            self.stream.close()


class Session:
    def __init__(self, root, settings):
        name = datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ("_演示" if settings.demo else "_实机")
        self.folder = Path(root) / "数据" / name
        self.folder.mkdir(parents=True, exist_ok=False)
        self.meta = {"version": "1.3.0", "started_utc": utc_now(), "settings": asdict(settings),
                     "coordinate_frame": "laser_beams: world; lasers[].beams: sensor-local polar converted to XY",
                     "fusion": {"frame": "body: +X forward, +Y left", "extrinsics": "current 1009 install_info",
                                "mirror_angles": settings.mirror_angles, "upside": "preserved without automatic reflection",
                                "timing": "latest scans; no synchronization or motion compensation"},
                     "timing": "1004 then 1009, separate queries; received_utc is PC time", "status": "connecting"}
        self.files = []
        try:
            self.raw = self._file("原始响应", "jsonl")
            self.frames = self._file("帧与位姿", "csv", ["frame", "pose_received_utc", "laser_received_utc", "x_m", "y_m", "angle_rad", "confidence", "valid_points", "invalid_points", "cycle_ms", "response_format", "laser_count", "sensor_timestamps_json", "stitched_lasers", "stitched_points", "timestamp_skew_ms", "angle_mirrored", "fusion_omissions_json"])
            self.points = self._file("激光点", "csv", ["frame", "laser_received_utc", "point_index", "x_world_m", "y_world_m", "device_name", "coordinate_frame", "x_m", "y_m", "angle_deg", "dist_m", "rssi", "x_laser_m", "y_laser_m", "data_nsec", "x_body_m", "y_body_m", "angle_mirrored", "install_x_m", "install_y_m", "install_yaw_deg", "fusion_status"]) if settings.save_points else None
            self._save_meta()
        except Exception:
            for file in self.files:
                file.close()
            raise

    def _file(self, stem, suffix, header=None):
        file = RollingFile(self.folder, stem, suffix, header)
        self.files.append(file)
        return file

    def _save_meta(self):
        with (self.folder / "会话信息.json").open("w", encoding="utf-8") as stream:
            json.dump(self.meta, stream, ensure_ascii=False, indent=2, allow_nan=False)

    def response(self, record, frame):
        record = dict(record, frame=frame)
        # Nonstandard numeric constants become text in parsed data; exact body is retained.
        self.raw.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
        self.raw.flush()

    def frame(self, frame, pose_record, laser_record, scans, invalid, cycle_ms, response_format, fusion):
        pose = pose_record["data"]
        timestamp = laser_record["received_utc"]
        device_times = {scan["name"]: scan["header"].get("data_nsec") for scan in scans}
        count = sum(len(scan["points"]) for scan in scans)
        skew = fusion["timestamp_skew_ms"]
        self.frames.writer.writerow([frame, pose_record["received_utc"], timestamp, pose["x"], pose["y"], pose["angle"], pose.get("confidence", ""), count, invalid, round(cycle_ms, 3), response_format, len(scans), json.dumps(device_times, ensure_ascii=False), fusion["stitched_lasers"], fusion["point_count"], "" if skew is None else round(skew, 4), self.meta["settings"]["mirror_angles"], json.dumps(fusion["omissions"], ensure_ascii=False)])
        body_by_index = {scan["source_index"]: scan for scan in fusion["scans"]}
        if self.points:
            for sensor_index, scan in enumerate(scans):
                local = scan["coordinate_frame"] == "laser"
                body = body_by_index.get(sensor_index)
                install = scan["install_info"]
                for point_index, point in enumerate(scan["samples"]):
                    x, y = point["x"], point["y"]
                    bx, by = body["points"][point_index] if body else ("", "")
                    self.points.writer.writerow([frame, timestamp, point["index"], "" if local else x, "" if local else y,
                        scan["name"], scan["coordinate_frame"], x, y, point.get("angle", ""), point.get("dist", ""),
                        point.get("rssi", ""), x if local else "", y if local else "", scan["header"].get("data_nsec", ""),
                        bx, by, body["angle_mirrored"] if body else "", install.get("x", ""), install.get("y", ""), install.get("yaw", ""), "ok" if body else "missing_transform"])
        self.meta["response_format"] = response_format
        self.meta["lasers"] = [{k: v for k, v in scan.items() if k not in ("points", "samples")} for scan in scans]
        for file in self.files:
            file.flush()

    def close(self, status, frames, error=""):
        try:
            for file in self.files:
                file.close()
        finally:
            self.meta.update(ended_utc=utc_now(), status=status, complete_frames=frames, error=error)
            self._save_meta()


def finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def validate_pose(record):
    if record.get("protocol_error"):
        raise CaptureError(record["protocol_error"] + "。请核对原始响应。")
    data = record["data"]
    if not all(finite(data.get(k)) for k in ("x", "y", "angle")):
        raise CaptureError("1004 缺少有效 x/y/angle 字段；请核对原始响应，请核对固件接口。")


def parse_points(record):
    if record.get("protocol_error"):
        raise CaptureError(record["protocol_error"] + "。请核对原始响应。")
    data = record["data"]
    beams = data.get("laser_beams")
    if not isinstance(beams, list):
        raise CaptureError(f"1009 未返回旧版 laser_beams 数组。实际字段：{list(data)[:15]}。请核对原始响应。")
    valid, invalid = [], 0
    for point in beams:
        if isinstance(point, list) and len(point) == 2 and all(finite(v) for v in point):
            valid.append((float(point[0]), float(point[1])))
        else:
            invalid += 1
    return valid, invalid


def normalize_scans(record):
    """Keep each sensor in its own coordinate frame; never blend local XY frames."""
    if record.get("protocol_error"):
        raise CaptureError(record["protocol_error"] + "。请核对原始响应。")
    data = record["data"]
    if "lasers" not in data:
        points, invalid = parse_points(record)
        scan = {"name": "legacy", "coordinate_frame": "world", "points": points, "invalid": invalid,
                "header": {}, "install_info": {}, "device_info": {},
                "samples": [{"index": i, "x": p[0], "y": p[1]} for i, p in enumerate(points)]}
        return "laser_beams", [scan], invalid
    if not isinstance(data["lasers"], list):
        raise CaptureError("1009 lasers 应为数组；请核对原始响应。")
    scans, invalid_total, used_names = [], 0, set()
    for sensor_index, laser in enumerate(data["lasers"]):
        if not isinstance(laser, dict) or not isinstance(laser.get("beams"), list):
            raise CaptureError("1009 不符合 laser_beams / lasers[].beams 格式；请核对原始响应。")
        info = laser.get("device_info") or {}
        header = laser.get("header") or {}
        install = laser.get("install_info") or {}
        if not all(isinstance(v, dict) for v in (info, header, install)):
            raise CaptureError("雷达设备信息结构不符合预期；请核对原始响应。")
        name = str(info.get("device_name") or f"laser_{sensor_index}")
        if name in used_names:
            name += f"#{sensor_index}"
        used_names.add(name)
        points, samples, invalid = [], [], 0
        minimum, maximum = info.get("min_range"), info.get("max_range")
        for index, beam in enumerate(laser["beams"]):
            if not isinstance(beam, dict):
                invalid += 1
                continue
            angle, distance = beam.get("angle"), beam.get("dist")
            if beam.get("valid") is not True or not finite(angle) or not finite(distance) or distance <= 0:
                invalid += 1
                continue
            if (finite(minimum) and distance < minimum) or (finite(maximum) and distance > maximum):
                invalid += 1
                continue
            # The actual 1009 response uses degrees; preserve polar data alongside XY.
            radians = math.radians(angle)
            x, y = distance * math.cos(radians), distance * math.sin(radians)
            points.append((x, y))
            samples.append({"index": index, "x": x, "y": y, "angle": angle, "dist": distance, "rssi": beam.get("rssi", "")})
        scans.append({"name": name, "coordinate_frame": "laser", "points": points, "samples": samples,
                      "invalid": invalid, "total_beams": len(laser["beams"]), "header": header,
                      "device_info": info, "install_info": install, "use_forLoc": laser.get("use_forLoc"),
                      "angle_unit": "degree", "distance_unit": "m"})
        invalid_total += invalid
    return "lasers", scans, invalid_total


class Collector(threading.Thread):
    def __init__(self, root, settings, emit, source_factory=None):
        super().__init__(daemon=True, name="SRC capture")
        self.root, self.settings, self.emit = root, settings, emit
        self.stop_event = threading.Event()
        self.source = (source_factory or (DemoSource if settings.demo else TcpSource))(settings, self.stop_event)
        self.latest, self.latest_lock = None, threading.Lock()
        self.frame_condition = threading.Condition(self.latest_lock)
        self.finished = False

    def stop(self):
        self.stop_event.set()
        self.source.close()
        with self.frame_condition:
            self.frame_condition.notify_all()

    def snapshot(self):
        with self.latest_lock:
            return self.latest

    def wait_for_frame(self, after_frame=0, timeout=None):
        with self.frame_condition:
            self.frame_condition.wait_for(
                lambda: (self.latest is not None and self.latest["frame"] > after_frame)
                or self.finished or self.stop_event.is_set(), timeout)
            return self.latest if self.latest is not None and self.latest["frame"] > after_frame else None

    def run(self):
        session, frames, error, status = None, 0, "", "stopped"
        started = time.monotonic()
        first_frame_at = None
        try:
            self.settings.validate()
            if self.root is not None:
                session = Session(self.root, self.settings)
                self.emit("session", str(session.folder))
            self.source.open()
            self.emit("running", "离线演示" if self.settings.demo else f"{self.settings.ip}:{self.settings.port}")
            while not self.stop_event.is_set():
                cycle_start = time.monotonic()
                frame = frames + 1
                pose = self.source.query(1004)
                if session:
                    session.response(pose, frame)
                validate_pose(pose)
                laser = self.source.query(1009, {"step": self.settings.step})
                if session:
                    session.response(laser, frame)
                # A raw consumer selects its sensors before decoding any beams.
                # File recording still needs full SDK geometry.
                if self.settings.raw_only and session is None:
                    response_format, scans, invalid = "raw", [], 0
                else:
                    response_format, scans, invalid = normalize_scans(laser)
                points = scans[0]["points"] if scans else []
                fusion = build_fusion(scans, pose["data"], self.settings.mirror_angles)
                cycle_ms = (time.monotonic() - cycle_start) * 1000
                if session:
                    session.frame(frame, pose, laser, scans, invalid, cycle_ms, response_format, fusion)
                frames = frame
                now = time.monotonic()
                if first_frame_at is None:
                    first_frame_at = now
                elapsed = now - started
                latest = {"frame": frame, "pose": pose["data"], "points": points, "invalid": invalid,
                          "scans": scans, "response_format": response_format,
                          "fusion": fusion,
                          "total_points": sum(len(scan["points"]) for scan in scans),
                          "cycle_ms": cycle_ms, "elapsed": elapsed, "actual_hz": (frames - 1) / max(now - first_frame_at, .001),
                          "laser": laser, "pose_record": pose, "demo": self.settings.demo}
                with self.frame_condition:
                    self.latest = latest
                    self.frame_condition.notify_all()
                if self.stop_event.wait(max(0, 1 / self.settings.hz - (time.monotonic() - cycle_start))):
                    break
        except Cancelled:
            pass
        except Exception as exc:
            if not self.stop_event.is_set():
                error, status = str(exc), "error"
        finally:
            self.source.close()
            if session:
                try:
                    session.close(status, frames, error)
                except Exception as exc:
                    status = "error"
                    error = (error + "；" if error else "") + f"保存结束信息失败：{exc}"
            try:
                self.emit("finished", {"status": status, "error": error, "frames": frames})
            finally:
                with self.frame_condition:
                    self.finished = True
                    self.frame_condition.notify_all()
