"""Example plugin: the smallest useful tool. Copy this file to start your own.

Small models don't know the current date or time, so this fixes a common
wrong answer. Enable it in agents.toml:

    [reins]
    plugins = ["plugins/clock.py"]
"""
from datetime import datetime

from reins import tool


@tool
def current_time():
    """Get the current local date and time."""
    return datetime.now().strftime("%A %d %B %Y, %H:%M")
