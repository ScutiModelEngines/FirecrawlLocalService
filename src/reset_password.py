"""Forgotten password: `docker compose exec firecrawl-local python -m src.reset_password`."""

from src.run import DATA_DIR
from src.store import SettingsStore


def main() -> None:
    code = SettingsStore(DATA_DIR).reset_password()
    print(f"Password cleared. Open the admin page and enter the setup code {code}")


if __name__ == "__main__":
    main()
