#!/usr/bin/env python3
"""Standalone entry point: python3 hermes_wrapped.py --help"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wrapped_core.engine import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
