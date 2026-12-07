"""PAPER-only headless runtime and versioned remote control API.

Keep this package import-free: child processes establish their data root before
importing vn.py, whose storage directory is selected at import time.
"""
