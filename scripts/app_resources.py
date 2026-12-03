"""Resources and system subprocesses work in source and frozen installations."""
import os
import sys
from pathlib import Path


def resource_path(name):
    # __file__ is under _internal/scripts in a PyInstaller onedir bundle.
    return Path(__file__).resolve().parent.parent / name


def system_environment():
    env = os.environ.copy()
    if getattr(sys, 'frozen', False):
        # System sudo/bash/ip must use system libraries, not the bundled Qt libs.
        original = env.pop('LD_LIBRARY_PATH_ORIG', None)
        if original is not None:
            env['LD_LIBRARY_PATH'] = original
        else:
            env.pop('LD_LIBRARY_PATH', None)
        for name in ('QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH', 'PYTHONHOME', 'PYTHONPATH'):
            env.pop(name, None)
    return env
