from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def check_python_version() -> None:
    if sys.version_info < (3, 11):
        print(f"Python 3.11+ required. Current version: {sys.version}")
        sys.exit(1)
    print(f"Python version: {sys.version}")


def install_requirements() -> None:
    requirements_path = Path(__file__).parent / "requirements.txt"
    if not requirements_path.exists():
        print("requirements.txt not found")
        sys.exit(1)
    print("Installing Python dependencies...")
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "-r", str(requirements_path)]
    )
    print("Dependencies installed successfully.")


def install_playwright() -> None:
    print("Installing Playwright Chromium browser...")
    subprocess.check_call([sys.executable, "-m", "playwright", "install", "chromium"])
    print("Playwright Chromium installed successfully.")


def create_directories() -> None:
    from config.settings import get_data_dir

    data_dir = get_data_dir()
    directories = [
        data_dir / "profile" / "resumes",
        data_dir / "profile" / "job_descriptions",
        data_dir / "browser_profile",
        data_dir / "backups",
    ]
    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)
    print(f"Data directories created at: {data_dir}")


def main() -> None:
    print("=" * 50)
    print("AutoApply Setup")
    print("=" * 50)

    check_python_version()
    install_requirements()
    install_playwright()
    create_directories()

    print()
    print("=" * 50)
    print("Setup complete!")
    print()
    print("Next steps:")
    print("  1. Run: python run.py")
    print("  2. Open http://localhost:5000 in your browser")
    print("=" * 50)


if __name__ == "__main__":
    main()
