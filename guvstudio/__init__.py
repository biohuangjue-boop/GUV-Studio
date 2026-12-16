"""GUV Studio. Keep process-level numerical libraries single-threaded per frame worker."""

import os

__version__ = "1.53.1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENCV_FOR_THREADS_NUM"] = "1"
