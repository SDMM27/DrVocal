from dataclasses import replace
from pathlib import Path

import pytest

from drvocal.intent import Intent, looks_like_command, parse


@pytest.mark.parametrize("text,action,args", [
    ("mets daft punk", "spotify.play", {"query": "daft punk"}),
    ("pause", "spotify.pause", {}),
    ("mets pause", "spotify.pause", {}),
    ("Mets la pause.", "spotify.pause", {}),
    ("Mes poses de la musique", "spotify.pause", {}),  # pause et pose sont homophones
    ("me pose", "spotify.pause", {}),
    ("MEPOS", "spotify.pause", {}),
    ("pause la musique", "spotify.pause", {}),
    ("mets en pose", "spotify.pause", {}),
    ("reprends la musique", "spotify.resume", {}),
    ("musique suivante", "spotify.next", {}),
    ("musique précédente", "spotify.previous", {}),
    ("musique precedente", "spotify.previous", {}),
    ("volume 40", "spotify.volume", {"level": "40"}),
    ("coupe mon micro", "discord.mute_self", {}),
    ("mets-moi en sourdine", "discord.deafen_self", {}),
    ("mets moi en sourdine", "discord.deafen_self", {}),
    ("prends une note", "notes.start", {}),
    ("écris dans général j'arrive", "discord.message", {"channel": "général", "text": "j'arrive"}),
    ("écris dans général j’arrive.", "discord.message", {"channel": "général", "text": "j’arrive"}),
    ("ecris dans salon de jeu salut tout le monde", "discord.message",
     {"channel": "salon de jeu", "text": "salut tout le monde"}),
    ("va dans le salon ranked", "discord.move_self", {"channel": "ranked"}),
    ("mute paul", "discord.mute_member", {"member": "paul"}),
    ("demande à claude sur dr vocal de corriger le test", "claude.prompt",
     {"project": "dr vocal", "prompt": "corriger le test"}),
    ("continue avec claude de ajouter un test", "claude.continue", {"prompt": "ajouter un test"}),
    ("ouvre le journal", "journal.open", {}),
    ("Montre le journal.", "journal.open", {}),
    ("affiche le journal", "journal.open", {}),
    ("Montre-moi le journal !", "journal.open", {}),
    ("montre moi le journal", "journal.open", {}),
    ("ouvre le journal de Dr Vocal", "journal.open", {}),
    ("Ouvre le journal de docteur vocal.", "journal.open", {}),
    ("ouvre le journal du doc vocal", "journal.open", {}),
    ("Ouvre, le journal de Dr. Vocal", "journal.open", {}),
    ("arrête Claude", "claude.stop", {}),
    ("Stop Claude.", "claude.stop", {}),
    ("arrête la session Claude", "claude.stop", {}),
    ("arrête la session de Claude", "claude.stop", {}),
    ("Mets Daft Punk !", "spotify.play", {"query": "Daft Punk"}),
    ("mets ferme discord", "spotify.play", {"query": "ferme discord"}),
])
def test_parse(text, action, args, settings):
    assert parse(text, settings) == Intent(action, args)


@pytest.mark.parametrize("text", [
    "", "   ", "euh", "supprime tous mes fichiers", "ferme discord", "ferme le jeu"])
def test_unknown_or_forbidden_gives_none(text, settings):
    assert parse(text, settings) is None


# Transcriptions reelles ou mesurees de "mets daft punk" avec faster-whisper small.
@pytest.mark.parametrize("text,query", [
    ("Medaft Punk", "daft Punk"),
    ("Mais d'aft punk.", "d'aft punk"),
    ("mais du Daft Punk.", "Daft Punk"),
    ("Mets du Daft Punk", "Daft Punk"),
    ("joue des", "des"),
    ("Mais d'arrière ! Mais d'arrière !", "d'arrière"),
    ("joue d'Ariana sur Spotify", "d'Ariana"),
    ("Je joue Daryana sur Spotify.", "Daryana"),
    ("mets Daft Punk dans Spotify", "Daft Punk"),
    ("mets sur spotify", "sur spotify"),
])
def test_misheard_play_is_still_play(text, query, settings):
    assert parse(text, settings) == Intent("spotify.play", {"query": query})


@pytest.mark.parametrize("text", [
    "merci", "message", "mais non je rigole pas du tout", "mais", "medaft"])
def test_misheard_play_rejects_ordinary_speech(text, settings):
    assert parse(text, settings) is None


@pytest.mark.parametrize("text,query", [
    ("MAIS GET LOCKY DE DAFT PUNK", "GET LOCKY DE DAFT PUNK"),
    ("Mais Get le kid de Daftpunk", "Get le kid de Daftpunk"),
    ("mais get lucky de daft punk sur spotify", "get lucky de daft punk"),
    ("mais one more time sur Spotify", "one more time"),
])
def test_long_misheard_mets_is_play(text, query, settings):
    assert parse(text, settings) == Intent("spotify.play", {"query": query})


@pytest.mark.parametrize("text", [
    "mais c'est un peu complique", "mais non", "mais c'est pas du tout ce que je voulais de toi",
    "mais je ne sais pas de quoi tu parles vraiment", "mais non je ne veux pas sur spotify",
    "mais pourquoi tu fais ca de cette facon la", "mais ce n'est pas la bonne chose pour moi",
    "Mais le prix de la baguette ?", "Mais la coupe du monde de 2018 ?",
    "Mais qui a gagné la coupe du monde de 2018 ?", "Mais quel est le prix de la baguette ?",
    "Mais la météo de demain à Paris ?", "Mais le président de la France",
    "Mais la capitale de l'Australie", "Mais le score du match de hier soir",
    "Mais Get Lucky de Daft Punk ?"])
def test_mais_conversation_is_not_play(text, settings):
    assert parse(text, settings) is None


@pytest.mark.parametrize("text,query", [
    ("peux-tu mettre Daft Punk", "Daft Punk"),
    ("Tu peux mettre Daft Punk ?", "Daft Punk"),
    ("est-ce que tu peux mettre Get Lucky", "Get Lucky"),
    ("tu peux me mettre du Daft Punk", "Daft Punk"),
    ("peux-tu jouer Get Lucky sur Spotify", "Get Lucky"),
    ("peux tu lancer Daft Punk s'il te plait", "Daft Punk"),
    ("tu peux mettre Daft Punk sur Spotify s'il te plaît", "Daft Punk"),
    ("mets-moi Daft Punk", "Daft Punk"),
    ("mets moi du Daft Punk", "Daft Punk"),
    ("joue-moi Get Lucky", "Get Lucky"),
    ("mets Daft Punk s'il te plait", "Daft Punk"),
])
def test_polite_play(text, query, settings):
    assert parse(text, settings) == Intent("spotify.play", {"query": query})


def test_polite_non_play_stays_untouched(settings):
    assert parse("tu peux parler", settings) == Intent("mode.speak", {})
    assert parse("peux-tu parler plus fort", settings) is None


def test_unknown_project_gives_none(settings):
    assert parse("demande à claude sur inconnu de corriger le test", settings) is None


@pytest.mark.parametrize("text,prompt", [
    ("continue avec claude dessine un logo", "dessine un logo"),
    ("continue avec claude quelque chose", "quelque chose"),
    ("continue avec claude de dessiner", "dessiner"),
    ("continue avec claude d'ajouter un test", "ajouter un test"),
])
def test_continue_prompt_not_truncated(text, prompt, settings):
    assert parse(text, settings) == Intent("claude.continue", {"prompt": prompt})


def test_project_prompt_starting_with_de_not_truncated(settings):
    assert parse("demande à claude sur dr vocal détecte les bugs", settings) == Intent(
        "claude.prompt", {"project": "dr vocal", "prompt": "détecte les bugs"})


def test_synonym_replaces_whole_utterance(settings):
    s = replace(settings, synonyms={"balance la suivante": "musique suivante"})
    assert parse("Balance la suivante !", s) == Intent("spotify.next", {})
    assert parse("balance la suivante", settings) is None


def test_synonym_to_unknown_phrase_gives_none(settings):
    s = replace(settings, synonyms={"fais un truc": "bidule inconnu"})
    assert parse("fais un truc", s) is None


def test_project_name_with_regex_chars(settings):
    s = replace(settings, projects={"c++": Path("x")}, discord_channels={"c++": 1})
    assert parse("demande à claude sur c++ de compiler", s) == Intent(
        "claude.prompt", {"project": "c++", "prompt": "compiler"})
    assert parse("écris dans c++ salut", s) == Intent(
        "discord.message", {"channel": "c++", "text": "salut"})


def test_pause_with_trailing_words_gives_none(settings):
    assert parse("pause demain", settings) is None


def test_different_sentences_are_not_merged(settings):
    assert parse("Pause. Musique suivante.", settings) is None


@pytest.mark.parametrize("text,query", [
    ("J'ouvre ma playlist Disco tier 4 sur Spotify.", "Disco tier 4"),
    ("Je vous ma playlist Rital list sur Spotify.", "Rital list"),
    ("lance ma playlist sport", "sport"),
    ("mets la playlist de chill", "chill"),
])
def test_my_playlist_anywhere_in_short_sentence(text, query, settings):
    mine = {"mine": "1"} if " ma " in text.lower() or " ma playlist" in text.lower() else {}
    assert parse(text, settings) == Intent("spotify.play", {"query": query, "kind": "playlist", **mine})


@pytest.mark.parametrize("text", ["lance le DJ sur Spotify", "mets le DJ", "DJ", "lance le di-jay",
                                  "Laisse le DJ.", "Là c'est DJ"])
def test_dj(text, settings):
    assert parse(text, settings) == Intent("spotify.dj", {})


def test_playlist_inside_discord_message_stays_a_message(settings):
    assert parse("écris dans général la playlist est cool", settings).action == "discord.message"


def test_artist_named_dj_is_still_a_search(settings):
    assert parse("mets DJ Snake", settings) == Intent("spotify.play", {"query": "DJ Snake"})


@pytest.mark.parametrize("text", ["mets de la musique", "lance la musique", "joue de la musique sur Spotify"])
def test_generic_music_request_resumes(text, settings):
    assert parse(text, settings) == Intent("spotify.resume", {})


@pytest.mark.parametrize("text,query", [
    ("Lance ma playlist, Rital List sur Spotify", "Rital List"),
    ("Lance, ma playlist Rital List sur Spotify.", "Rital List"),
])
def test_inner_punctuation_from_whisper_is_ignored_for_playlists(text, query, settings):
    assert parse(text, settings) == Intent("spotify.play", {"query": query, "kind": "playlist", "mine": "1"})


def test_inner_punctuation_is_stripped_from_play_queries(settings):
    assert parse("Mets, Daft Punk.", settings) == Intent("spotify.play", {"query": "Daft Punk"})


def test_my_playlist_is_marked_mine_but_the_playlist_is_not(settings):
    assert parse("lance mes playlists sport", settings).args.get("mine") == "1"
    assert "mine" not in parse("lance la playlist sport", settings).args


@pytest.mark.parametrize("text,name", [
    ("Retiens cette playlist sous le nom En boucle", "En boucle"),
    ("retiens cette playlist sous le nom de En boucle.", "En boucle"),
    ("Retiens, cette playlist, comme На повторе.", "На повторе"),
    ("Enregistre cette playlist sous le nom daily mix 1 !", "daily mix 1"),
    ("enregistre cette playlist comme Sport", "Sport"),
    ("Retiens cette playlist en tant que Sport", "Sport"),
    ("Appelle cette playlist Chill", "Chill"),
    ("retiens ce morceau sous le nom Mon tube", "Mon tube"),
    ("retiens ce titre comme Mon tube", "Mon tube"),
    ("enregistre cet album sous le nom Vieux disque", "Vieux disque"),
    ("appelle cet artiste Mon groupe", "Mon groupe"),
])
def test_remember_phrasings(text, name, settings):
    assert parse(text, settings) == Intent("spotify.remember", {"name": name})


@pytest.mark.parametrize("text", [
    "Like ce titre.", "like ce morceau", "Ajoute ce titre à mes titres likés.", "Ajoute, ce morceau, à mes titres likés !",
    "ajoute aux titres likés", "Ajoute cette chanson à mes titres likés", "Mets ce titre en favori.",
    "mets ce titre en favoris", "J'aime ce titre.", "j'aime ce morceau",
])
def test_like_phrasings(text, settings):
    assert parse(text, settings) == Intent("spotify.like", {})


@pytest.mark.parametrize("text,playlist", [
    ("Ajoute ce titre à ma playlist Rital List.", "Rital List"),
    ("ajoute ce morceau à ma playlist sport", "sport"),
    ("Ajoute, cette chanson, à ma playlist На повторе !", "На повторе"),
    ("Mets ce titre dans ma playlist chill", "chill"),
    ("Ajoute à ma playlist Road Trip.", "Road Trip"),
    ("ajoute ça dans ma playlist soirée", "soirée"),
])
def test_add_to_playlist_phrasings(text, playlist, settings):
    assert parse(text, settings) == Intent("spotify.add_to_playlist", {"playlist": playlist})


@pytest.mark.parametrize("text", ["Annule.", "annule ça", "Annule le dernier ajout.", "annule le dernier", "Retire-le.", "retire le"])
def test_undo_phrasings(text, settings):
    assert parse(text, settings) == Intent("spotify.undo", {})


def test_cancel_claude_stays_claude_stop_and_playlist_add_is_not_a_play(settings):
    assert parse("annule Claude", settings) == Intent("claude.stop", {})
    assert parse("Ajoute ce titre à ma playlist Rital List", settings).action != "spotify.play"


@pytest.mark.parametrize("text,args", [
    ("Monte le volume", {"step": "up"}),
    ("Montre le volume sur Spotify", {"step": "up"}),
    ("Augmente un peu le son.", {"step": "up"}),
    ("Plus fort", {"step": "up"}),
    ("Baisse le volume", {"step": "down"}),
    ("Moins fort", {"step": "down"}),
    ("Mets le volume à 30", {"level": "30"}),
    ("Volume 80 %", {"level": "80"}),
])
def test_volume_commands(text, args, settings):
    assert parse(text, settings) == Intent("spotify.volume", args)


# Phrases reelles du journal du 2026-11-06 : "la playlist" et "ce son" lancaient la playlist au lieu d'ajouter.
@pytest.mark.parametrize("text,playlist", [
    ("Ajoute ce son à la playlist, la big list", "la big list"),
    ("Ajoute ce titre à la playlist Cloud List.", "Cloud List"),
    ("Ajoute ça dans la playlist Metal", "Metal"),
    ("Rajoute ce truc à une playlist Rock Blues", "Rock Blues"),
])
def test_add_to_playlist_accepts_la_playlist_and_ce_son(text, playlist, settings):
    assert parse(text, settings) == Intent("spotify.add_to_playlist", {"playlist": playlist})


@pytest.mark.parametrize("text", ["Ajoute moi un truc bizarre", "Ajouter", "Rajoute la playlist"])
def test_misunderstood_add_never_plays_music(text, settings):
    assert parse(text, settings) is None


def test_remember_the_playlist_playing_now_without_quotes(settings):
    text = "Enregistre la playlist qui est jouée en ce moment sur Spotify sous le nom de «Ruskaya Sumyarka»."
    assert parse(text, settings) == Intent("spotify.remember", {"name": "Ruskaya Sumyarka"})


@pytest.mark.parametrize("text,step", [("Mets le son plus fort", "up"), ("Mets la musique moins fort", "down")])
def test_mets_le_son_plus_fort_is_volume(text, step, settings):
    assert parse(text, settings) == Intent("spotify.volume", {"step": step})


@pytest.mark.parametrize("text", [
    "importe mes sessions Claude", "importe les sessions claude", "importe Claude", "ouvre mes sessions Claude"])
def test_claude_import_phrasings(text, settings):
    assert parse(text, settings) == Intent("claude.import", {})


@pytest.mark.parametrize("text", ["IMPORTES MES SESSION CLOUD", "importez mes sessions Claud", "Importe mes sessions Clode."])
def test_claude_import_understands_whisper_variants(text, settings):
    # Whisper entend souvent "Cloud" pour "Claude" (journal du 2026-11-09)
    assert parse(text, settings) == Intent("claude.import", {})


def test_other_claude_commands_understand_cloud(settings):
    assert parse("arrête Cloud", settings) == Intent("claude.stop", {})
    assert parse("continue avec Cloud pour ajouter un test", settings) == Intent("claude.continue", {"prompt": "pour ajouter un test"})


def test_playlist_import_is_not_claude_import(settings):
    for text in ("importe ce titre dans ma playlist X", "ajoute ce titre dans ma playlist X"):
        got = parse(text, settings)
        assert got is None or got.action != "claude.import"


@pytest.mark.parametrize("text, action, args", [
    ("Prends la voix de Tom.", "voice.set", {"name": "tom"}),
    ("mets la voix Siwis", "voice.set", {"name": "siwis"}),
    ("Voix Gilles", "voice.set", {"name": "gilles"}),
    ("Change de voix.", "voice.next", {}),
    ("une autre voix", "voice.next", {}),
    ("Tais-toi.", "mode.silent", {}),
    ("mode silencieux", "mode.silent", {}),
    ("Reparle.", "mode.speak", {}),
    ("tu peux parler", "mode.speak", {}),
    ("mets Daft Punk", "spotify.play", {"query": "Daft Punk"}),
])
def test_voice_and_mode_rules(text, action, args, settings):
    assert parse(text, settings) == Intent(action, args)


@pytest.mark.parametrize("text, expected", [
    ("envoie bonjour à", True),
    ("Mets le truc là", True),
    ("coupe le micro de", True),
    ("Qui a gagné la coupe du monde en 2014 ?", False),
    ("coupe du monde 2014, qui a gagné ?", False),
    ("Va-t-il pleuvoir demain ?", False),
    ("quelle heure est-il", False),
])
def test_looks_like_command(text, expected):
    assert looks_like_command(text) is expected


# "mets" entendu "mais", suivi de "le titre ..." (journal du 9 decembre, titre russe).
@pytest.mark.parametrize("text,query", [
    ("Mets le titre Actrice de Icegergert", "Actrice de Icegergert"),
    ("mais le titre actrice de Ice Girl Gert sur Spotify", "actrice de Ice Girl Gert"),
    ("Mets la chanson Get Lucky", "Get Lucky"),
])
def test_title_word_is_not_part_of_the_query(text, query, settings):
    assert parse(text, settings) == Intent("spotify.play", {"query": query})


def test_mais_le_prix_stays_conversation(settings):
    assert parse("mais le prix de la baguette a encore monte", settings) is None


_APPS = ("steam", "discord")


@pytest.mark.parametrize("text, action, args", [
    ("ouvre Steam", "system.open_app", {"app": "Steam"}),
    ("lance discord", "system.open_app", {"app": "discord"}),
    ("tu peux ouvrir Steam", "system.open_app", {"app": "Steam"}),
    ("lance Daft Punk", "spotify.play", {"query": "Daft Punk"}),
    ("mets le son de Discord à 40", "system.app_volume", {"app": "Discord", "level": "40"}),
    ("baisse le son du jeu", "system.app_volume", {"app": "jeu", "step": "down"}),
    ("monte Discord de 10", "system.app_volume", {"app": "Discord", "step": "up", "amount": "10"}),
    ("coupe le son de Chrome", "system.app_volume", {"app": "Chrome", "mute": "on"}),
    ("remets le son de Chrome", "system.app_volume", {"app": "Chrome", "mute": "off"}),
    ("monte le volume de 5", "spotify.volume", {"step": "up", "amount": "5"}),
    ("tu peux monter le volume de 5", "spotify.volume", {"step": "up", "amount": "5"}),
    ("monte le volume", "spotify.volume", {"step": "up"}),
    ("baisse le son de Spotify", "spotify.volume", {"step": "down"}),
    ("baisse la musique", "spotify.volume", {"step": "down"}),
])
def test_app_and_volume_phrasings(text, action, args, settings):
    assert parse(text, settings, _APPS) == Intent(action, args)


def test_open_unknown_app_stays_play(settings):
    assert parse("ouvre Steam", settings) == Intent("spotify.play", {"query": "Steam"})


@pytest.mark.parametrize("text", [
    "descends dans le salon general", "baisse la lumiere", "monte le chauffage", "monte les escaliers",
    "baisse le son de ma playlist",
])
def test_bare_volume_verbs_on_unknown_target_are_not_app_volume(text, settings):
    assert parse(text, settings, _APPS) is None


def test_bare_step_on_alias_and_game(settings):
    assert parse("baisse le navigateur", settings) == Intent("system.app_volume", {"app": "le navigateur", "step": "down"})
    assert parse("monte mon jeu de 5", settings) == Intent("system.app_volume", {"app": "mon jeu", "step": "up", "amount": "5"})


@pytest.mark.parametrize("text", ["parlons russe", "parle-moi en russe", "mode russe", "passe en russe", "on parle russe",
                                  "Parlons russe."])
def test_enter_russian_mode(text, settings):
    assert parse(text, settings) == Intent("mode.russian", {})


@pytest.mark.parametrize("text", ["давай по-французски", "Давай по-французски!", "говори по-французски",
                                  "хватит по-русски", "выйди из русского режима", "французский режим",
                                  "on arrête le russe", "reparle français", "mode français",
                                  "давай по французски", "хватит по русски"])
def test_leave_russian_mode(text, settings):
    assert parse(text, settings) == Intent("mode.french", {})


@pytest.mark.parametrize("text,action", [
    ("стоп", "spotify.pause"), ("Стоп.", "spotify.pause"), ("пауза", "spotify.pause"),
    ("дальше", "spotify.next"), ("следующий", "spotify.next"), ("следующая", "spotify.next"),
    ("назад", "spotify.previous"), ("продолжи", "spotify.resume"), ("отмена", "spotify.undo"),
])
def test_russian_reflexes(text, action, settings):
    assert parse(text, settings) == Intent(action, {})


def test_russian_guards(settings):
    assert parse("mets du russe", settings) != Intent("mode.russian", {})
    assert parse("Привет, как дела?", settings) is None
