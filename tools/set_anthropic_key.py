"""Enregistre la cle de l'API Anthropic (cerveau Claude) dans le coffre chiffre de Dr Vocal (jamais dans config.toml).

Usage : uv run python tools/set_anthropic_key.py        (demande la cle ; coller avec un clic droit)
        uv run python tools/set_anthropic_key.py --remove
"""
import getpass
import sys

from drvocal.secrets_store import describe_key, sanitize_key
from drvocal.storage import default_store

NAME = "anthropic_api_key"


def main(argv: list[str]) -> int:
    store = default_store()
    if "--remove" in argv:
        store.delete(NAME)
        print("Cle Anthropic supprimee.")
        return 0
    key = sanitize_key(getpass.getpass("Cle API Anthropic (console.anthropic.com > API keys) : "))
    if not key:
        print("Aucune cle saisie, rien n'a change.")
        return 1
    store.set(NAME, key)
    print(f"Cle Anthropic enregistree ({describe_key(key)}). Relance Dr Vocal pour activer les questions libres.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
