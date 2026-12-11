"""Falcon shared guards (ADR 0056): small building blocks that make recurring bug classes impossible to repeat.

- ``zbm_guards.strict_bool`` (C1): only a real ``bool`` (or an explicitly listed wire form) is a boolean.
- ``zbm_guards.boundary`` (C2): known dependency/store/ledger errors answer 4xx/503 with a fixed detail, unknown
  errors a generic 500 with no traceback.
- ``zbm_guards.deadline`` (C3): an httpx call bounded by ONE overall deadline across connect, write and every read.
- ``zbm_guards.parity`` (C4): a test helper asserting switch-off outputs are byte-identical to a main baseline.

Not adopted by any lane yet (that comes after the red team). Import the submodule you need; this package imports
nothing on its own so that a lane pays only for what it uses.
"""
