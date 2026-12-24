"""Test-only compatibility fixtures for the supported local environments."""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import pytest


if sys.platform == "win32" and sys.version_info >= (3, 13):

    @pytest.fixture
    def tmp_path() -> Path:
        """Create an isolated writable path on Python 3.13+ Windows.

        Pytest 8.3 creates its default base directory with mode ``0o700``.
        Python 3.13 maps that mode to a Windows ACL which can deny the test
        process access in restricted shells.  A new directory with Windows'
        default inherited ACL remains isolated by its UUID and is removed after
        the test.
        """

        path = Path(tempfile.gettempdir()) / f"classroom-posture-pytest-{uuid4().hex}"
        path.mkdir()
        try:
            yield path
        finally:
            shutil.rmtree(path, ignore_errors=True)
