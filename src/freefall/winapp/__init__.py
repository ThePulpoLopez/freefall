"""Freefall's Windows tray app (the counterpart of the macOS Freefall.app)."""


def main() -> int:
    from .app import main as run

    return run()
