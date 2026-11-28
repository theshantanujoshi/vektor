"""vektor: Local-first gameplay performance attribution engine."""

import os

# Keep OpenBLAS single-threaded by default so memory-tight Windows systems
# running Trackmania concurrently do not exhaust commit charge on import.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

__all__ = ["__version__"]
__version__ = "0.1.0"
