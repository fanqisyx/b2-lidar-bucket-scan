"""Fit candidate bucket cross-sections in SRC body coordinates (metres)."""
from __future__ import annotations

from dataclasses import dataclass
import math

Point = tuple[float, float]
DEFAULT_DIAMETER_MARGIN_M = .05


@dataclass(frozen=True)
class Scan:
    name: str
    origin: Point
    samples: tuple[tuple[int, Point], ...]


@dataclass(frozen=True)
class Candidate:
    center: Point
    radius_m: float
    rms_m: float
    count: int


@dataclass(frozen=True)
class BucketFilters:
    min_distance_m: float = 0
    max_distance_m: float | None = None
    min_points: int = 7
    max_rms_m: float = .025
    min_diameter_m: float | None = None
    max_diameter_m: float | None = None

    def __post_init__(self):
        if not math.isfinite(self.min_distance_m) or self.min_distance_m < 0:
            raise ValueError("最近桶心距离须为非负有限数值")
        if self.max_distance_m is not None and (
                not math.isfinite(self.max_distance_m) or self.max_distance_m < self.min_distance_m):
            raise ValueError("最远桶心距离须不小于最近距离")
        if type(self.min_points) is not int or self.min_points < 3:
            raise ValueError("最少拟合点数须为不小于 3 的整数")
        if not math.isfinite(self.max_rms_m) or self.max_rms_m < 0:
            raise ValueError("最大 RMS 须为非负有限数值")

    def diameter_range(self, target):
        low, high = self.min_diameter_m, self.max_diameter_m
        if low is None:
            low = max(.001, target - DEFAULT_DIAMETER_MARGIN_M)
        if high is None:
            high = target + DEFAULT_DIAMETER_MARGIN_M
        if not 0 < low <= target <= high or not math.isfinite(high):
            raise ValueError("请满足 0 < 直径下限 ≤ 目标桶直径 ≤ 直径上限")
        return low, high


DEFAULT_BUCKET_FILTERS = BucketFilters()


def _runs(samples):
    run = []
    previous_index = None
    for index, point in samples:
        if run and (index - previous_index > 3 or math.dist(point, run[-1]) > .18):
            yield run
            run = []
        run.append(point)
        previous_index = index
    if run:
        yield run


def _fit(points, origin):
    count = len(points)
    mx = sum(point[0] for point in points) / count
    my = sum(point[1] for point in points) / count
    xx = xy = yy = sx = sy = 0.0
    for x, y in points:
        x -= mx
        y -= my
        sq = x*x + y*y
        xx += x*x
        yy += y*y
        xy += x*y
        sx += x*sq / 2
        sy += y*sq / 2
    det = xx*yy - xy*xy
    if det <= 1e-12:
        return None
    cx = mx + (yy*sx - xy*sy) / det
    cy = my + (xx*sy - xy*sx) / det
    center = (cx, cy)
    if (mx-cx)*(origin[0]-cx) + (my-cy)*(origin[1]-cy) <= 0:
        return None
    radii = [math.dist(center, point) for point in points]
    fitted = sum(radii) / count
    angles = sorted(math.atan2(y-cy, x-cx) for x, y in points)
    gaps = [right-left for left, right in zip(angles, angles[1:])]
    gaps.append(angles[0]+math.tau-angles[-1])
    if math.tau - max(gaps) < math.radians(42):
        return None
    rms = math.sqrt(sum((value-fitted)**2 for value in radii) / count)
    if max(abs(value-fitted) for value in radii) > .065:
        return None
    return Candidate(center, fitted, rms, count)


def _arc_fits(run, origin, low, high, min_points):
    """Split mixed clusters only when the full run is not a coherent arc."""
    count = len(run)
    if count < min_points:
        return
    full = _fit(run, origin)
    if full is not None:
        yield full
        return
    for width in sorted({min_points, 7, 11, 17, 25, 37, 55, 81}):
        if width < min_points:
            continue
        if width >= count:
            break
        step = max(2, width // 5)
        starts = list(range(0, count-width, step)) + [count-width]
        for first in starts:
            last = first+width
            chord = math.dist(run[first], run[last-1])
            if low*.275 <= chord <= high*1.2:
                fit = _fit(run[first:last], origin)
                if fit is not None:
                    yield fit


def detect(scans, diameter_m, filters=DEFAULT_BUCKET_FILTERS):
    """Return deduplicated geometric candidates, without choosing a task target."""
    low, high = filters.diameter_range(diameter_m)
    radius = diameter_m / 2
    candidates = []
    for scan in scans:
        for run in _runs(scan.samples):
            for fit in _arc_fits(run, scan.origin, low, high, filters.min_points):
                if fit.rms_m > filters.max_rms_m:
                    continue
                # Allow only floating-point noise at an exact limit, before any rounding.
                if not low - 1e-10 <= 2 * fit.radius_m <= high + 1e-10:
                    continue
                distance = math.hypot(*fit.center)
                if distance < filters.min_distance_m:
                    continue
                if filters.max_distance_m is not None and distance > filters.max_distance_m:
                    continue
                candidates.append(fit)
    # The most supported arc wins across overlapping windows and sensors.
    candidates.sort(key=lambda item: (-item.count, item.rms_m, abs(item.radius_m-radius)))
    selected = []
    merge_distance = min(.24, radius*.4)
    for item in candidates:
        if not any(math.dist(item.center, chosen.center) <= merge_distance for chosen in selected):
            selected.append(item)
    return sorted(selected, key=lambda item: item.center)
