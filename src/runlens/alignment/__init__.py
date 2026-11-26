"""Track geometry, spatial progress alignment, and deterministic segmentation."""

from runlens.alignment.segments import (
    TrackSegment,
    compute_segment_outcomes,
    partition_segments,
)
from runlens.alignment.spatial import (
    AlignedTrajectory,
    RouteDivergenceInterval,
    align_run_to_track,
)
from runlens.alignment.track_geometry import (
    ReferenceLine,
    TrackGeometry,
    build_track_geometry_from_centerline,
    infer_track_geometry_from_runs,
)

__all__ = [
    "AlignedTrajectory",
    "ReferenceLine",
    "RouteDivergenceInterval",
    "TrackGeometry",
    "TrackSegment",
    "align_run_to_track",
    "build_track_geometry_from_centerline",
    "compute_segment_outcomes",
    "infer_track_geometry_from_runs",
    "partition_segments",
]
