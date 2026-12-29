"""Errors raised by the stores (SAD 5.1)."""

class StoreError(Exception):
    code = "store_error"


class NotFound(StoreError):
    code = "not_found"


class Duplicate(StoreError):
    code = "duplicate"
