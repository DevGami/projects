"""
tests/conftest.py
=================
pytest configuration: adds project root to sys.path so imports work.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
