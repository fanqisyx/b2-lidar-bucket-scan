"""Planar scan stitching using each sensor's current API 1009 extrinsics.

No calibration is fitted and no device settings are written. Timestamp skew is
reported; the resulting cloud is not claimed to be hardware-synchronized.
"""
import math


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def laser_to_body(points, install, mirror_angles=False):
    """XY from r*cos(angle), r*sin(angle); yaw is degrees, translation is meters.

    upside is preserved as metadata, not guessed to mean a second reflection.
    mirror_angles is an explicit per-session choice, recorded in saved files.
    """
    if not isinstance(install, dict) or not all(is_number(install.get(k)) for k in ("x", "y", "yaw")):
        raise ValueError("缺少有效的 install_info.x/y/yaw")
    yaw = math.radians(install["yaw"])
    c, s = math.cos(yaw), math.sin(yaw)
    sign = -1 if mirror_angles else 1
    return [(install["x"] + c*x - s*sign*y, install["y"] + s*x + c*sign*y) for x, y in points]


def world_to_body(points, pose):
    if not isinstance(pose, dict) or not all(is_number(pose.get(k)) for k in ("x", "y", "angle")):
        raise ValueError("缺少有效机器人地图位姿")
    c, s = math.cos(pose["angle"]), math.sin(pose["angle"])
    return [(c*(x-pose["x"]) + s*(y-pose["y"]), -s*(x-pose["x"]) + c*(y-pose["y"])) for x,y in points]


def timestamp_skew_ms(scans):
    if len(scans) < 2:
        return None
    values = []
    for scan in scans:
        value = scan.get("header", {}).get("data_nsec")
        if isinstance(value, bool):
            return None
        try:
            if not isinstance(value, (str, int)):
                return None
            timestamp = int(value)
            if timestamp < 0:
                return None
            values.append(timestamp)
        except (TypeError, ValueError):
            return None
    return (max(values)-min(values))/1_000_000


def build_fusion(scans, pose, mirror_angles=False):
    body_scans, omissions = [], []
    for index, scan in enumerate(scans):
        try:
            if scan["coordinate_frame"] == "laser":
                install = scan.get("install_info", {})
                points = laser_to_body(scan["points"], install, mirror_angles)
                origin, heading = (install["x"], install["y"]), math.radians(install["yaw"])
            elif scan["coordinate_frame"] == "world":
                points = world_to_body(scan["points"], pose)
                origin, heading = None, None
            else:
                raise ValueError("未知坐标系")
            body_scans.append({"name": scan["name"], "source_index": index, "points": points,
                               "origin": origin, "heading_rad": heading,
                               "coordinate_frame": "body", "angle_mirrored": bool(mirror_angles and scan["coordinate_frame"]=="laser")})
        except (ValueError, KeyError, TypeError) as exc:
            omissions.append({"name": scan.get("name", f"laser_{index}"), "reason": str(exc)})
    return {"scans": body_scans, "omissions": omissions, "received_lasers": len(scans),
            "stitched_lasers": len(body_scans), "point_count": sum(len(s["points"]) for s in body_scans),
            "timestamp_skew_ms": timestamp_skew_ms(scans), "mirror_angles": mirror_angles,
            "timing": "latest scans; no synchronization or motion compensation"}
