"""Volume et sourdine par application via Windows Core Audio (pycaw)."""
from __future__ import annotations

import difflib
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from drvocal.actions import Catalogue, Outcome
from drvocal.intent import Intent

DEFAULT_STEP = 15
ALIASES: dict[str, str | tuple[str, ...]] = {
    "discord": "discord",
    "le navigateur": ("chrome", "msedge", "firefox", "opera", "brave"),
    "chrome": "chrome",
    "edge": "msedge",
    "firefox": "firefox",
    "steam": "steamwebhelper",
}
NOT_GAME = {"discord", "spotify", "chrome", "msedge", "firefox", "opera", "brave", "steamwebhelper",
            "python", "pythonw", "drvocal", "explorer", "ms-teams", "teams", "msedgewebview2", "steam",
            "epicgameslauncher", "nvcontainer", "audiodg"}
GAME_NAMES = {"le jeu", "mon jeu", "jeu"}


@dataclass
class AppAudio:
    process: str  # nom d'executable sans .exe, minuscules
    display: str
    get_volume: Callable[[], int]
    set_volume: Callable[[int], None]
    set_mute: Callable[[bool], None]


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c)).strip()


def list_sessions() -> list[AppAudio]:
    from pycaw.pycaw import AudioUtilities  # import paresseux : Windows seulement

    apps: list[AppAudio] = []
    for session in AudioUtilities.GetAllSessions():
        process = session.Process
        if process is None:
            continue
        try:
            name = process.name().lower().removesuffix(".exe")
        except Exception:  # processus termine entre-temps : on ignore cette session
            continue
        volume = session.SimpleAudioVolume
        apps.append(AppAudio(
            process=name,
            display=session.DisplayName or name,
            get_volume=lambda v=volume: round(v.GetMasterVolume() * 100),
            set_volume=lambda level, v=volume: v.SetMasterVolume(level / 100, None),
            set_mute=lambda mute, v=volume: v.SetMute(1 if mute else 0, None),
        ))
    return apps


def resolve(spoken: str, sessions: list[AppAudio]) -> list[AppAudio]:
    wanted = _fold(spoken)
    if wanted in GAME_NAMES:
        return [s for s in sessions if s.process not in NOT_GAME]
    alias = ALIASES.get(wanted)
    if alias is not None:
        processes = {alias} if isinstance(alias, str) else set(alias)
        return [s for s in sessions if s.process in processes]
    exact = [s for s in sessions if wanted in (_fold(s.process), _fold(s.display))]
    if exact:
        return exact
    names = {_fold(n) for s in sessions for n in (s.process, s.display)}
    close = difflib.get_close_matches(wanted, list(names), n=1, cutoff=0.75)
    if not close:
        return []
    return [s for s in sessions if close[0] in (_fold(s.process), _fold(s.display))]


def target_level(current: int, level: int | None, step: str | None, amount: int | None) -> int:
    if level is not None:
        return max(0, min(level, 100))
    delta = amount if amount is not None and 1 <= amount <= 100 else DEFAULT_STEP
    return max(0, min(current + delta if step == "up" else current - delta, 100))


def register_system_audio(catalogue: Catalogue, sessions: Callable[[], list[AppAudio]] = list_sessions) -> None:
    async def app_volume(intent: Intent) -> Outcome:
        spoken = intent.args.get("app", "")
        name = spoken.strip().capitalize()
        level_arg = intent.args.get("level")
        if level_arg is not None and not level_arg.isdecimal():
            return Outcome(False, "Je n'ai pas compris le volume.")
        found = resolve(spoken, sessions())
        if _fold(spoken) in GAME_NAMES and len({s.process for s in found}) > 1:
            return Outcome(False, "Plusieurs jeux jouent du son, dites son nom.")
        if not found:
            what = "Le jeu" if _fold(spoken) in GAME_NAMES else name
            return Outcome(False, f"{what} ne joue pas de son en ce moment.")
        mute = intent.args.get("mute")
        amount_arg = intent.args.get("amount", "")
        amount = int(amount_arg) if amount_arg.isdecimal() else None
        step = intent.args.get("step")
        for app in found:
            if mute in ("on", "off"):
                app.set_mute(mute == "on")
            elif level_arg is not None or step in ("up", "down"):
                app.set_volume(target_level(app.get_volume(), int(level_arg) if level_arg else None, step, amount))
            else:
                return Outcome(False, "Je n'ai pas compris le volume.")
        shown = found[0].display if len(found) == 1 and found[0].display.isalpha() else name
        shown = shown[:1].upper() + shown[1:]
        if mute in ("on", "off"):
            return Outcome(True, f"{shown} en sourdine." if mute == "on" else f"{shown} n'est plus en sourdine.")
        final = found[0].get_volume() if level_arg is None else target_level(0, int(level_arg), None, None)
        return Outcome(True, f"{shown} à {final} %.")

    catalogue.register("system.app_volume", app_volume)
