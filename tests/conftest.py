from __future__ import annotations

from pathlib import Path

import pytest

from flightdebrief.config import Config

ROOT = Path(__file__).resolve().parent.parent
RAW_IGC = ROOT / "raw-igc"
SYNTHETIC = ROOT / "tests" / "fixtures" / "synthetic"
GOLDEN_DATA = ROOT / "tests" / "golden" / "data"

REAL_FLIGHTS = sorted(RAW_IGC.glob("*.igc"))

# raw-igc/ holds the pilot's own flight logs and is gitignored, so a fresh
# clone has the golden snapshots but not the files they were generated from.
# Skip the golden suite in that case rather than failing it -- the unit tests
# run off committed synthetic fixtures and still cover the logic.
requires_real_flights = pytest.mark.skipif(
    not REAL_FLIGHTS,
    reason=f"no IGC files in {RAW_IGC} (gitignored; add your own logs to run these)",
)


@pytest.fixture
def config() -> Config:
    return Config()


@pytest.fixture
def synthetic() -> Path:
    return SYNTHETIC


@pytest.fixture
def sample_flight() -> Path:
    """A real, short flight -- the 11-11 sledder the original spec validated
    its launch/landing detection against.

    Skips rather than fails when the gitignored flight logs aren't present.
    """
    path = RAW_IGC / "nishant.20261111-121235.igc"
    if not path.exists():
        pytest.skip(f"{path} not present (raw-igc/ is gitignored)")
    return path
