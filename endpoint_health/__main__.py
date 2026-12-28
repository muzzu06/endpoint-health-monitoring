"""Allow ``python3 -m endpoint_health``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
