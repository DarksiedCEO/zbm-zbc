"""``python3 -m api``: the name under which the backup's owner starts every service. The program is ``serve.py``."""

from __future__ import annotations

import sys


def main() -> int:
    import serve

    return serve.main()


if __name__ == "__main__":
    sys.exit(main())
