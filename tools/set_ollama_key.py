"""Enregistre la cle de la recherche web Ollama dans le coffre chiffre de Dr Vocal (jamais dans config.toml).

Usage : uv run python tools/set_ollama_key.py        (demande la cle)
        uv run python tools/set_ollama_key.py --remove
"""
import getpass
import sys

from drvocal.secrets_store import describe_key, sanitize_key
from drvocal.storage import default_store

NAME = "ollama_api_key"


def main(argv: list[str]) -> int:
    store = default_store()
    if "--remove" in argv:
        store.delete(NAME)
        print("Cle Ollama supprimee.")
        return 0
    key = sanitize_key(getpass.getpass("Cle API Ollama (ollama.com > Settings > Keys) : "))
    if not key:
        print("Aucune cle saisie, rien n'a change.")
        return 1
    store.set(NAME, key)
    print(f"Cle Ollama enregistree ({describe_key(key)}). Relance Dr Vocal pour activer la recherche web.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
