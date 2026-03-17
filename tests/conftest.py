"""
Shared fixtures and helpers for the Trend Catcher test suite.
"""

import sys
import os

# Ensure the project root is on sys.path so that `engine.*` and `risk.*`
# imports resolve without requiring an installed package.
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
