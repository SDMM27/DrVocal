"""Ecarte les prises ou la phrase de reveil n'est pas entendue (dite trop tard, trop bas, couverte).

    uv run python tools/verify_takes.py "dis bolek" [--device cuda]

Chaque prise de data/voice/wake/<phrase>/ est transcrite par Whisper (vocabulaire : la phrase) ;
celles ou `wake_phrase_heard` ne retrouve pas la phrase sont listees dans rejected.txt, dans le
meme dossier, avec la transcription en commentaire. tools/train_wake.py et tools/eval_voice.py
ignorent ces prises. Les WAV ne sont jamais deplaces ni supprimes ; relancer reecrit la liste.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import train_wake  # noqa: E402

from drvocal.app import wake_phrase_heard  # noqa: E402
from drvocal.audio.stt import Transcriber  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("phrase")
    ap.add_argument("--model", default="small")
    ap.add_argument("--device", default="cuda", help="cuda ou cpu")
    args = ap.parse_args()

    phrase = args.phrase.strip().lower()
    folder = train_wake.ROOT / "data" / "voice" / "wake" / train_wake.slug(phrase)
    transcriber = Transcriber(args.model, args.device)
    lines, takes = [], train_wake.list_takes(folder)
    for p in takes:
        text = transcriber.transcribe(train_wake.read_wav(p), vocabulary=phrase).strip()
        if not wake_phrase_heard(text, [phrase]):
            lines.append(f"{p.name}  # {text!r}")
            print(f"rejetee {p.name} : {text!r}")
    (folder / train_wake.REJECTED).write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    print(f"{len(takes) - len(lines)}/{len(takes)} prises gardees ; liste : {folder / train_wake.REJECTED}")


if __name__ == "__main__":
    main()
