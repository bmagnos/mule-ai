"""The factory mod (mods/factory): a building bought with Start on your own
plot on the map; it multiplies the plot's output (x2, at most 20 units)."""
from __future__ import annotations

from mule_game import modding
from mule_game.engine.input import Button
from mule_game.world import ai, events, production, scoring, turn
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species
from mule_game.world.planet import new_game
from mule_game.world.rng import Random

import test_town as T


def colony(difficulty=Difficulty.BEGINNER):
    players = [Player(PlayerColor(p), Species.MECHTRON, True) for p in range(4)]
    c = Colony(difficulty, players, rng=Random.power_on())
    new_game(c)
    c.round = 1
    return c


def give(c, column, row, player=0, outfit=Good.FOOD):
    plot = c.plot_at(column, row)
    plot.owner, plot.outfit = c.players[player], outfit
    return plot


def test_a_factory_doubles_the_output_and_the_cap_is_20():
    modding.activate(["factory"])
    c = colony()
    plain = give(c, 0, 0, outfit=Good.ENERGY)      # plains: energy 3
    built = give(c, 8, 4, outfit=Good.ENERGY)
    built.building = "factory"
    production.produce(c)
    assert plain.production == 3 and built.production == 6
    assert production.clamp_output(15, c, plain) == 15          # every M.U.L.E. may make up to 20
    assert production.clamp_output(15, c, built) == 20          # 30, at most 20
    assert production.clamp_output(0x90, c, built) == 0         # (a negative spread result)


def test_settings_multiplier_and_cap():
    modding.activate(["factory"], {"factory": {"multiplier": 3, "cap": 12}})
    c = colony()
    built = give(c, 8, 4, outfit=Good.ENERGY)
    built.building = "factory"
    production.produce(c)
    assert built.production == 9
    assert production.clamp_output(5, c, built) == 12


def test_without_the_mod_a_building_does_nothing():
    c = colony()
    built = give(c, 8, 4, outfit=Good.ENERGY)
    built.building = "factory"
    production.produce(c)
    assert built.production == 3
    assert production.clamp_output(15, c, built) == 8


def test_the_factory_counts_in_the_land_score():
    c = colony()
    built = give(c, 8, 4, outfit=Good.ENERGY)
    before = scoring.player_score(c, c.players[0]).land
    built.building = "factory"
    assert scoring.player_score(c, c.players[0]).land == before          # (mod off)
    modding.activate(["factory"], {"factory": {"cost": 650}})
    assert scoring.player_score(c, c.players[0]).land == before + 650


def test_a_rich_computer_player_builds_one_factory_a_turn_on_its_best_plot():
    modding.activate(["factory"])
    c = colony(Difficulty.STANDARD)
    player = c.players[2]
    player.money = 3000
    for row in (1, 3):
        give(c, 3, row, player=2, outfit=Good.SMITHORE)
    give(c, 5, 2, player=2, outfit=Good.ENERGY)                 # (all next to the town)
    c.round = 2
    factory = modding.building("factory")
    clock = turn.TurnClock(turn.development_time(c, player))
    steps = ai.development_turn(c, player, clock)
    built = []
    for step in steps:
        if isinstance(step, ai.InstallMule):
            choice = factory.computer_choice(c, player)       # (where it would build now)
        if isinstance(step, ai.BuildOnPlot):
            built.append(step)
    assert len(built) == 1 and built[0].cost == 300
    assert built[0].plot is choice and choice.owner is player and choice.building == "factory"
    assert sum(p.building == "factory" for p in c.all_plots()) == 1


def test_a_computer_player_keeps_its_money_and_builds_nothing_late():
    modding.activate(["factory"])
    c = colony(Difficulty.STANDARD)
    player = c.players[2]
    give(c, 5, 2, player=2, outfit=Good.ENERGY)
    player.money = 400                              # $300 would leave less than $200
    clock = turn.TurnClock(turn.development_time(c, player))
    assert not [s for s in ai.development_turn(c, player, clock) if isinstance(s, ai.BuildOnPlot)]
    player.money, c.round = 5000, c.last_round      # one round left: it can not pay back twice
    clock = turn.TurnClock(turn.development_time(c, player))
    assert not [s for s in ai.development_turn(c, player, clock) if isinstance(s, ai.BuildOnPlot)]


def out_on_the_map(app, plot=(5, 2)):
    """A human turn: into town, then straight out to the right onto ``plot``."""
    scene, _ = T.into_town(app, plot=plot)
    town = app.scene
    town.x, town.y, town.scroll = 0xF0, 0xC8, town.scroll_max
    T.hold(app, Button.RIGHT, 3)
    T.hold(app, 0, 30)                                   # (the map is being built)
    assert app.scene is scene and scene.on_map
    return scene


def test_start_on_your_own_plot_buys_a_factory():
    app = T.make_app()
    modding.activate(["factory"])          # (after the App: a headless App turns mods off)
    colony, player = app.colony, app.colony.players[0]
    give(colony, 5, 2, outfit=Good.FOOD)
    scene = out_on_the_map(app)
    money = player.money
    T.tap(app, Button.START, then=10)
    assert colony.plot_at(5, 2).building == "factory"
    assert player.money == money - 300
    assert ("build" in [w for _, w, *_ in scene.state.log])
    T.tap(app, Button.START, then=10)                     # a second one: refused
    assert player.money == money - 300


def test_start_is_refused_on_someone_elses_plot_or_without_money():
    app = T.make_app()
    modding.activate(["factory"])
    colony, player = app.colony, app.colony.players[0]
    give(colony, 0, 0)                                     # (the player's plot is elsewhere)
    give(colony, 5, 2, player=1)
    scene = out_on_the_map(app, plot=(0, 0))
    T.tap(app, Button.START, then=10)
    assert colony.plot_at(5, 2).building is None
    colony.plot_at(5, 2).owner = player
    player.money = 10
    T.hold(app, 0, 120)
    T.tap(app, Button.START, then=10)
    assert colony.plot_at(5, 2).building is None and player.money == 10
    assert [w for _, w, *_ in scene.state.log].count("build refused") == 2


def test_start_does_nothing_on_the_map_without_the_mod():
    app = T.make_app()
    colony, player = app.colony, app.colony.players[0]
    give(colony, 5, 2, outfit=Good.FOOD)
    out_on_the_map(app)
    money = player.money
    T.tap(app, Button.START, then=10)
    assert colony.plot_at(5, 2).building is None and player.money == money


def test_a_computer_turn_on_the_map_builds_a_factory():
    app = T.make_app()
    modding.activate(["factory"])
    colony, player = app.colony, app.colony.players[3]
    give(colony, 5, 2, player=3, outfit=Good.ENERGY)
    player.money = 5000
    for good in Good:
        colony.store.price[good] = 200                   # (worth it at any outfit)
    scene, done = T.start_turn(app, 3)
    T.hold(app, 0, 3000)
    assert done
    assert "computer build" in [w for _, w, *_ in scene.state.log]
    assert colony.plot_at(5, 2).building == "factory"


def test_events_keep_a_factory_plots_output_above_8():
    c = colony()
    built = give(c, 8, 4, outfit=Good.ENERGY)
    food = give(c, 0, 0, outfit=Good.FOOD)
    built.production, food.production = 16, 16
    events.sunspot_activity(c)
    assert built.production == 8                              # (no mods: the original's 8)
    modding.activate(["factory"])
    built.production, food.production = 16, 16
    events.sunspot_activity(c)
    assert built.production == 19
    events.acid_rain(c)
    assert built.production in (17, 18)                       # -1, and -1 more in the rain's row
    assert food.production in (17, 20)                        # +1, or +3 and +1 in its row
