"""flightdebrief: paragliding IGC flight log analysis."""
from .analysis import Analysis, analyze
from .config import Config
from .report import to_dict

__all__ = ["Analysis", "analyze", "Config", "to_dict"]
