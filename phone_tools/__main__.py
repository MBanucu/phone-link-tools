"""Allow `python -m phone_tools` to behave like `phone-state`."""

from .state import main

if __name__ == "__main__":
    raise SystemExit(main())
