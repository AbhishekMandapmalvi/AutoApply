"""Set or remove a source key locally without command-line or browser exposure."""

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.sources.settings import KEYED, delete_key, set_key  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["set", "remove"])
    parser.add_argument("source", choices=KEYED)
    args = parser.parse_args()
    try:
        if args.action == "set":
            set_key(args.source, getpass.getpass("Chave da fonte (oculta): ").strip())
            print("Chave salva no cofre do sistema.")
        else:
            delete_key(args.source)
            print("Chave removida do cofre.")
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
