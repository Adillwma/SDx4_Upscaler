"""Errors whose message is written for the person using the app."""


class EngineError(Exception):
    """A problem that can be shown to the user as is."""


class Cancelled(Exception):
    """Raised inside a job when the user cancels it."""
