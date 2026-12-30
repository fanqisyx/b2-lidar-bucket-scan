"""Loopback transport and barrel-detection checks for the B2 lidar source."""

from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest


SOURCE = Path(__file__).resolve().parents[1]
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

from detector import Scan, detect  # noqa: E402
from src_lidar import LidarClient, Settings  # noqa: E402
from loopsrc import LoopSRC, payload  # noqa: E402


def scans_from_frame(frame: dict) -> list[Scan]:
    return [Scan(item["name"], item["origin"], tuple(enumerate(item["points"])))
            for item in frame["fusion"]["scans"]]


class LoopSRCTests(unittest.TestCase):
    def client(self, port: int) -> LidarClient:
        settings = Settings(ip="127.0.0.1", port=port, hz=5.0, timeout=1.0,
                            save_points=False)
        return LidarClient(settings, include_raw=True)

    def test_payload_contains_two_installed_lasers_and_a_barrel_arc(self):
        data = payload()
        self.assertEqual([row["device_info"]["device_name"] for row in data["lasers"]],
                         ["laser1", "laser2"])
        for row in data["lasers"]:
            self.assertEqual(len(row["beams"]), 31)
            self.assertTrue(all(beam["valid"] for beam in row["beams"]))
            self.assertEqual(set(row["install_info"]), {"x", "y", "yaw", "upside"})

    def test_sdk_loopback_and_detector_find_expected_barrel(self):
        with LoopSRC() as src:
            with self.client(src.port) as client:
                frame = client.wait_for_frame(timeout=2.0)
            self.assertIsNotNone(frame)
            hits = detect(scans_from_frame(frame), 1.2)
        self.assertEqual(len(hits), 1)
        hit = hits[0]
        self.assertLess(math.dist(hit.center, (1.6, -0.16)), 0.002)
        self.assertAlmostEqual(hit.radius_m * 2, 1.2, places=3)

    def test_freeze_keeps_sensor_timestamps_and_empty_is_valid_non_bucket_data(self):
        with LoopSRC(freeze=True) as src:
            with self.client(src.port) as client:
                first = client.wait_for_frame(timeout=2.0)
                second = client.wait_for_frame(after_frame=first["frame"], timeout=2.0)
            first_times = [row["header"]["data_nsec"] for row in first["raw_responses"]["1009"]["data"]["lasers"]]
            second_times = [row["header"]["data_nsec"] for row in second["raw_responses"]["1009"]["data"]["lasers"]]
            self.assertEqual(first_times, second_times)

            src.empty = True
            with self.client(src.port) as client:
                frame = client.wait_for_frame(timeout=2.0)
            self.assertEqual(detect(scans_from_frame(frame), 1.2), [])
            self.assertTrue(all(beam["valid"] for row in frame["raw_responses"]["1009"]["data"]["lasers"]
                                for beam in row["beams"]))


if __name__ == "__main__":
    unittest.main()
