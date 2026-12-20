"""Smoke test: the environment is set up and the key libraries import."""

import shutil


def test_core_libraries_import():
    import flask  # noqa: F401
    import openai  # noqa: F401
    import pydantic  # noqa: F401
    import robot  # noqa: F401
    import Browser  # noqa: F401  (robotframework-browser)


def test_app_package_imports():
    import app  # noqa: F401


def test_node_is_available():
    # robotframework-browser needs Node.js to run Playwright.
    assert shutil.which("node") is not None
