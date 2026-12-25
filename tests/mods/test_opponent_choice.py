"""The opponent screen (scenes/opponents.py): with the personalities or the
cunning computers on, the player chooses what plays each computer seat; the
choice reaches the strategies and is remembered. With no such mod (and
headless) the setup flow is the original's."""
from __future__ import annotations

from test_auction import make_colony, run

from mule_game import modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.scenes.opponents import OpponentScene, computer_colours, opponent_screen
from mule_game.scenes.setup import SetupState, start_first_round
from mule_game.world import auction as A
from mule_game.world.model import Good, PlayerColor, Species
from mule_game.world.rng import Random

from mods.ai_personalities.strategies.strategy import GenomeStrategy
from mods.smart_ai import SmartComputer

BOTH = ["ai_personalities", "smart_ai"]


def one_human(colour=PlayerColor.GREEN) -> SetupState:
    state = SetupState()
    state.humans = 1
    state.colors[0], state.species[0] = colour, Species.HUMANOID
    return state


def make_app(tmp_path, mods, settings=None, presses=(), choose=True) -> App:
    script = []
    for button in presses:                  # one press every 4 frames
        script += [0, 0, 0, int(button)]
    app = App(headless=True, pads_script=script + [0] * 4)
    app.mods_settings_path = str(tmp_path / "mods_enabled.toml")
    app.set_mods(mods, settings)
    app.choose_opponents = choose
    return app


# ------------------------------------------------------------------ when it shows
def test_no_screen_with_no_mods_or_other_mods_or_headless(tmp_path):
    state = one_human()
    assert opponent_screen(make_app(tmp_path, []), state) is None
    assert opponent_screen(make_app(tmp_path, ["terrain"]), state) is None
    assert opponent_screen(make_app(tmp_path, BOTH, choose=False), state) is None
    app = App(headless=True)                # headless: never (unless asked)
    app.set_mods(BOTH)
    assert opponent_screen(app, state) is None
    app = make_app(tmp_path, [])
    start_first_round(app, one_human())     # the original: straight into the game
    assert app.colony is not None and modding.OPPONENTS_STATE not in app.colony.mod_state


def test_screen_with_either_mod_and_no_screen_without_computers(tmp_path):
    for mods in (["ai_personalities"], ["smart_ai"], BOTH):
        assert isinstance(opponent_screen(make_app(tmp_path, mods), one_human()), OpponentScene)
    everyone = SetupState(humans=4, colors=list(PlayerColor)[:4], species=[Species.HUMANOID] * 4)
    assert opponent_screen(make_app(tmp_path, BOTH), everyone) is None


def test_seats_are_the_colours_the_humans_left():
    assert computer_colours(one_human(PlayerColor.GREEN)) == ["blue", "magenta", "red"]
    assert computer_colours(one_human(PlayerColor.BLUE)) == ["green", "magenta", "red"]


def test_options_and_defaults_follow_the_mods():
    modding.activate(["smart_ai"], {"smart_ai": {"computers": "red"}})
    assert [o.id for o in modding.opponent_options()] == ["cunning"]
    assert modding.default_opponent("red") == "cunning"
    assert modding.default_opponent("blue") == "original"
    modding.activate(BOTH, {"ai_personalities": {"blue": "adaptive", "green": "original",
                                                 "magenta": "random", "red": "original"}})
    ids = [o.id for o in modding.opponent_options()]
    assert ids == ["cunning", "neural", "adaptive", "spoiler", "helper", "colony", "director", "random"]
    assert modding.default_opponent("blue") == "adaptive"
    assert modding.default_opponent("magenta") == "random"
    assert modding.default_opponent("green") == "cunning"     # personalities leave it: cunning
    neural = next(o for o in modding.opponent_options() if o.id == "neural")
    assert neural.stars == 5 and neural.name == "Neural Champion" and neural.species == "flapper"
    assert neural.description.startswith("The strongest opponent.")
    adaptive = next(o for o in modding.opponent_options() if o.id == "adaptive")
    assert adaptive.stars == 5 and adaptive.species == "flapper"


def test_training_only_personalities_are_never_in_the_game_but_still_play_in_the_tools():
    """The league's other personalities ("training_only" files) are not
    offered, seated or drawn by the game, but the tools' p:<id> entrants
    (the fast sim, the neural training's pools) still play them."""
    from mods.ai_personalities import catalogue, in_game
    from mods.ai_personalities.strategies import genome as G
    from mule_game.sim import play_game
    every = G.personalities()
    assert set(in_game(every)) == {"neural", "adaptive", "spoiler", "helper", "colony", "director"}
    hidden = set(every) - set(in_game(every))
    assert {"champion", "contender", "powerlord", "lucky", "shark"} <= hidden
    modding.activate(BOTH, {"ai_personalities": {c: "random" for c in ("blue", "green", "magenta", "red")}})
    assert not hidden & {o.id for o in modding.opponent_options()}
    assert not hidden & {o.id for o in catalogue()}
    colony = make_colony([0] * 4, humans=0)
    modding.set_opponents(colony, {"blue": "champion", "green": "random", "magenta": "random", "red": "random"})
    got = [modding.computer_strategy(colony, p) for p in colony.players]
    assert got[0] is None                                    # an old choice of a retired one: ORIGINAL
    assert all(getattr(g, "name", "") in ("Adaptive Champion", "Neural Champion") for g in got[1:])
    modding.deactivate()
    r = play_game(5, "beginner", ["p:champion", "p:powerlord", "p:contender", "p:adaptive"], engine="c")
    assert len(r.record["scores"]) == 4


# ------------------------------------------------------------------ using it
def test_cycling_all_and_start_give_the_colony_its_opponents(tmp_path):
    settings = {"ai_personalities": {"blue": "original", "magenta": "original", "red": "original"},
                "smart_ai": {"computers": "red"}}
    presses = [Button.RIGHT,                 # blue: ORIGINAL -> CUNNING
               Button.DOWN, Button.RIGHT, Button.RIGHT,   # magenta: -> CUNNING -> first personality
               Button.DOWN, Button.LEFT,     # red: CUNNING -> ORIGINAL
               Button.START]
    app = make_app(tmp_path, BOTH, settings, presses)
    state = one_human()
    start_first_round(app, state)
    scene = app._next
    assert isinstance(scene, OpponentScene)
    assert scene.choice == {"blue": "original", "magenta": "original", "red": "cunning"}
    first = scene.options[2].id
    app.run(frames=len(presses) * 4 + 2)
    assert app.colony is not None
    assert app.colony.mod_state[modding.OPPONENTS_STATE] == {
        "blue": "cunning", "magenta": first, "red": "original"}
    assert not isinstance(app.scene, OpponentScene)
    # remembered: blue starts on CUNNING next time; ALL sets every seat; A on PLAY starts
    app = make_app(tmp_path, BOTH, settings)
    assert OpponentScene(app, one_human()).choice["blue"] == "cunning"
    (tmp_path / "mods_enabled.toml").unlink()
    app = make_app(tmp_path, BOTH, settings, [Button.DOWN, Button.DOWN, Button.DOWN, Button.LEFT,
                                              Button.DOWN, Button.A])
    start_first_round(app, one_human())
    app.run(frames=30)
    assert set(app.colony.mod_state[modding.OPPONENTS_STATE].values()) == {"random"}


def test_choices_reach_the_strategies():
    modding.activate(BOTH, {"ai_personalities": {"blue": "adaptive", "green": "adaptive",
                                                 "magenta": "adaptive", "red": "adaptive"}})
    colony = make_colony([0] * 4, humans=0)
    modding.set_opponents(colony, {"blue": "original", "green": "cunning",
                                   "magenta": "neural", "red": "random"})
    got = [modding.computer_strategy(colony, p) for p in colony.players]
    assert got[0] is None                                    # ORIGINAL: no mod plays it
    assert isinstance(got[1], SmartComputer)                 # CUNNING, despite the settings
    assert got[2].name == "Neural Champion"
    assert got[3] is not None and not isinstance(got[3], SmartComputer)
    assert modding.computer_species(colony, colony.players[1]) is Species.FLAPPER
    # no choice: each mod's settings, by colour (a human in blue: green is the Adaptive Champion)
    colony = make_colony([0] * 4, humans=1)
    got = [modding.computer_strategy(colony, p) for p in colony.players[1:]]
    assert all(isinstance(g, GenomeStrategy) and g.name == "Adaptive Champion" for g in got)


def test_seats_chosen_original_play_exactly_like_the_original():
    def play(mods=None, choose=False):
        if mods:
            modding.activate(mods, {"ai_personalities": {c: "adaptive" for c in
                                                         ("blue", "green", "magenta", "red")}})
        colony = make_colony([2, 8, 1, 6], Good.FOOD)
        if choose:
            modding.set_opponents(colony, {c: "original" for c in ("green", "magenta", "red")})
        a = A.GoodsAuction(colony, Good.FOOD)
        run(a, lambda f: [0x08 if f > 500 else 0, 0, 0, 0])
        return [p.money for p in colony.players], [p.goods[Good.FOOD] for p in colony.players], \
            colony.rng.next_byte(), a.frames
    plain = play()
    assert play(BOTH, choose=True) == plain


def test_choice_is_remembered_until_the_settings_change(tmp_path):
    path = str(tmp_path / "mods_enabled.toml")
    modding.save_choice(BOTH, path, {"ai_personalities": {"blue": "random"}})
    modding.save_opponents({"blue": "neural", "red": "cunning"},
                           {"blue": "random", "red": "random"}, path)
    assert modding.load_opponents({"blue": "random", "red": "random"}, path) == \
        {"blue": "neural", "red": "cunning"}
    # the settings changed for red since: the new default wins there
    assert modding.load_opponents({"blue": "random", "red": "adaptive"}, path) == \
        {"blue": "neural", "red": "adaptive"}
    # the mods screen and the NORMAL/MODS choice keep the table
    modding.save_choice(BOTH, path, {"ai_personalities": {"blue": "random"}})
    modding.save_start(modding.START_MODS, path)
    assert modding.load_choice(path) == BOTH
    assert modding.load_opponents({"blue": "random"}, path) == {"blue": "neural"}
    # and the screen starts from it
    app = make_app(tmp_path, BOTH)
    scene = OpponentScene(app, one_human())
    assert scene.choice["blue"] == "neural"


def test_every_opponent_is_described_and_its_description_fits():
    """Every opponent the screen offers (ORIGINAL, CUNNING, each personality,
    RANDOM) has its own description (mods/ai_personalities/opponents.py),
    and it fits the screen's panel even with the most seats (4 or 7
    computers), as do its name and note - and the mods screen's opponent page."""
    from mods.ai_personalities import catalogue
    from mods.ai_personalities import opponents as O
    from mods.ai_personalities.strategies import genome as G
    from mule_game.scenes import mods_screen as M
    from mule_game.scenes.opponents import (DESCRIPTION_LINES, DETAIL_COLUMN, ORIGINAL, SPECIES_COLUMN,
                                            VALUE_WIDTH, wrap)
    from mods.ai_personalities import in_game
    for pid in in_game(G.personalities()):
        assert pid in O.FLAVOUR or pid in O.NOTES, pid
    modding.activate(["ai_personalities"])
    options = [ORIGINAL, *modding.opponent_options()]
    ids = [o.id for o in options]
    assert {"original", "cunning", "random", *in_game(G.personalities())} == set(ids)
    for o in options + catalogue():
        assert o.description and len(wrap(o.description)) <= DESCRIPTION_LINES, o.id
        assert len(M.wrap(o.description, 28)) <= M.OPPONENT_LINES, o.id
        assert len(o.name) <= VALUE_WIDTH and len(o.note) < SPECIES_COLUMN - DETAIL_COLUMN, o.id
    assert ORIGINAL.description == O.ORIGINAL_TEXT


def test_the_panel_has_room_for_the_longest_description(tmp_path):
    from mule_game.scenes.opponents import DESCRIPTION_LINES, LAST_DESCRIPTION_ROW, HELP, OpponentScene
    for mods, settings, seats in ((["ai_personalities"], {}, 4),
                                  (["big_colony", "ai_personalities"], {"big_colony": {"players": 8}}, 8)):
        for humans in range(1, 4):            # (the title: 1-4 players)
            modding.activate(mods, settings)
            state = SetupState(rng=Random(), seats=seats, humans=humans)
            humans_colours = [PlayerColor.GREEN, PlayerColor.BLUE, PlayerColor.RED][:humans]
            state.colors = humans_colours + [None] * (seats - humans)
            state.species = [Species.HUMANOID] * humans + [None] * (seats - humans)
            scene = OpponentScene(App(headless=True), state, settings_path=str(tmp_path / "s.toml"))
            top = scene.detail_row
            assert top % 2 == 1 and top >= scene.row(len(scene.items) - 1) + 2
            assert LAST_DESCRIPTION_ROW - (top + 3) + 1 >= DESCRIPTION_LINES
            assert LAST_DESCRIPTION_ROW < min(row for _, row, _ in HELP) - 1
            assert all(col + len(text) <= 31 for col, _, text in HELP)
