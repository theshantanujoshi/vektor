"""Trackmania (2020) adapter, synthetic proving suite, telemetry loaders, and public refs."""

from runlens.adapters.trackmania.adapter import TrackmaniaAdapter
from runlens.adapters.trackmania.ingest import (
    load_openplanet_jsonl,
    load_telemetry_file,
    load_tmdojo_telemetry,
)
from runlens.adapters.trackmania.public_refs import (
    GbxHeaderInfo,
    TrackmaniaPublicClient,
    inspect_gbx_header,
)
from runlens.adapters.trackmania.synthetic import (
    SyntheticCircuitSpec,
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
    simulate_synthetic_run,
)

__all__ = [
    "GbxHeaderInfo",
    "SyntheticCircuitSpec",
    "TrackmaniaAdapter",
    "TrackmaniaPublicClient",
    "build_synthetic_circuit_geometry",
    "generate_synthetic_suite",
    "inspect_gbx_header",
    "load_openplanet_jsonl",
    "load_telemetry_file",
    "load_tmdojo_telemetry",
    "simulate_synthetic_run",
]
