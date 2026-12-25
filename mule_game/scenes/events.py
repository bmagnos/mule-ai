"""The colony's random event of the round, shown on the production screen.

There are eight: pest attack, pirate ship, acid rain storm, planetquake,
sunspot activity, meteorite strike, radiation and fire in the store. Which
one happens, and what it does, is decided in world/events.py; here each gets
its title, its message, its animation and its sound, at the moment the
original shows them. Some events strike before the production marks are
shown (they change the output), others after (they take what was made).

Every animation that uses random numbers (sun spots, radiation sparks) draws
them from colony.rng in the original's order.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Iterator

from ..world.model import Difficulty, Good
from . import world_calls
from .arrival import LANDING_SOUND, SHIP_Y, TAKEOFF_FRAMES, TAKEOFF_SOUND, fly_in
from .map_view import (MapObject, all_plots, plot_object_position, plot_pixel_position)

if TYPE_CHECKING:
    from .production import ProductionScene

PAUSE_AFTER_MARKS = 30

SOUND_SUNSPOT = "sound_15_sunspot"
SOUND_QUAKE_AND_PESTS = "sound_16_planetquake_and_pests"
SOUND_METEORITE = "sound_19_meteorite"
SOUND_ACID_RAIN_AND_FIRE = "sound_20_acid_rain_and_store_fire"
SOUND_RADIATION = "sound_21_radiation"

GOOD_NAMES = {Good.FOOD: "FOOD", Good.ENERGY: "ENERGY",
              Good.SMITHORE: "SMITHORE", Good.CRYSTITE: "CRYSTITE"}


def play_round_event(scene: "ProductionScene", event) -> Iterator[None]:
    """Show ``event`` (a world.events.RoundEvent), the production marks
    included."""
    handler = HANDLERS[event.name]
    yield from handler(scene, event)


# --- events that change the output before it is shown -------------------

def acid_rain(scene, event):
    """A rain cloud crosses one map row: food up, energy down."""
    scene.bottom_message("ACID RAIN STORM")
    yield
    scene.top_message("  FOOD OUTPUT UP,^  ENERGY REDUCED.")
    yield from scene.wait(5)
    row = world_calls.apply_round_event(scene.colony, event)
    _, y = plot_pixel_position(0, row)
    cloud = MapObject("gfx_acid_rain", 0, 0x14, y - 4)
    scene.objects["cloud"] = cloud
    yield from scene.play_sample(SOUND_ACID_RAIN_AND_FIRE)
    right = scene.layout.bounds[1] - 0x0C          # 0xDC (a mod's bigger map: its right side)
    while cloud.x < right:
        yield from scene.wait(10)
        cloud.x += 8
        cloud.graphic = "gfx_acid_rain_2" if cloud.graphic == "gfx_acid_rain" else "gfx_acid_rain"
    del scene.objects["cloud"]
    yield from scene.show_production()
    yield from scene.wait(PAUSE_AFTER_MARKS)


def radiation(scene, event):
    """Radiation hits a plot (not the leader's): its M.U.L.E. goes crazy and
    runs away."""
    plot = world_calls.apply_round_event(scene.colony, event)
    if plot is None:
        yield from scene.show_production()
        return
    rng = scene.colony.rng
    scene.bottom_message(" RADIATION")
    yield
    scene.top_message("   MULE GOES CRAZY!")
    yield
    x, y = plot_pixel_position(plot.column, plot.row)
    spark = MapObject("gfx_radiation", 0, x, y)
    scene.objects["spark"] = spark
    yield from scene.play_sample(SOUND_RADIATION)
    for _ in range(15):
        spark.x = x + rng.below(0x10)
        spark.y = y - rng.below(0x18)
        yield from scene.wait(5)
    del scene.objects["spark"]
    yield from scene.play_sample(SOUND_RADIATION)
    yield from mule_runs_away(scene, plot)
    yield from scene.show_production()
    yield from scene.wait(PAUSE_AFTER_MARKS)


def mule_runs_away(scene, plot):
    col_x, _ = plot_pixel_position(plot.column, plot.row)
    marker = (plot.column, plot.row)
    _, bottom = plot_object_position(plot.column, plot.row)
    mule = MapObject("gfx_map_walk", 0, col_x + 8, bottom - 24)
    scene.objects["mule"] = mule
    scene.redraw_plot(plot)
    yield
    step = 0
    while 0 <= mule.x < scene.screen.WIDTH and mule.y < scene.screen.HEIGHT:
        mule.x += 2
        step += 1
        mule.frame = 1 + (step >> 2) % 4
        yield
    del scene.objects["mule"]
    scene.hidden_markers.discard(marker)


def meteorite(scene, event):
    """A meteorite falls on a plot and leaves a crater (on Tournament: a
    new crystite deposit)."""
    scene.bottom_message("METEORITE STRIKE")
    yield
    if scene.colony.difficulty is Difficulty.TOURNAMENT:
        scene.top_message(" METEOR MAKES NEW^ CRYSTITE DEPOSIT.")
    plot = world_calls.apply_round_event(scene.colony, event)
    x, y = plot_pixel_position(plot.column, plot.row)
    impact_y = y - 8
    halfway = impact_y // 2
    three_quarters = halfway // 2 + halfway
    rock = MapObject("gfx_meteorite", 0, x - 4, 0)
    scene.objects["rock"] = rock
    while True:
        yield from scene.wait(7)
        if rock.y >= halfway:
            break
        rock.y += 8
    rock.graphic, rock.x = "gfx_meteorite_2", rock.x + 6
    while True:
        rock.y += 8
        yield from scene.wait(7)
        if rock.y >= three_quarters:
            break
    rock.graphic, rock.x = "gfx_meteorite_3", rock.x + 2
    while rock.y < impact_y:
        rock.y += 8
        yield from scene.wait(7)
    rock.graphic = "gfx_meteorite_4"
    scene.hidden_markers.add((plot.column, plot.row))
    rock.y += 5
    rock.x += 3
    yield
    yield from scene.play_sample(SOUND_METEORITE)
    yield from scene.wait(60)
    del scene.objects["rock"]
    scene.hidden_markers.discard((plot.column, plot.row))
    scene.redraw_plot(plot)
    yield from scene.show_production()
    yield from scene.wait(PAUSE_AFTER_MARKS)


def planetquake(scene, event):
    """The ground shakes; mining output is halved."""
    scene.bottom_message("  PLANETQUAKE")
    yield
    scene.top_message(" MINING PRODUCTION^ HALF OF NORMAL.")
    yield from scene.wait(5)
    world_calls.apply_round_event(scene.colony, event)
    yield from scene.play_sample(SOUND_QUAKE_AND_PESTS)
    yield from shake_screen(scene)
    yield from scene.wait(90)
    yield from scene.show_production()
    yield from scene.wait(PAUSE_AFTER_MARKS)


def shake_screen(scene):
    """Six quick shakes: the picture moves down 8 pixels and back, 2 per frame."""
    offset, going_down, shakes_left = 2, True, 5
    scene.screen.scroll(0, offset)
    while True:
        yield
        if going_down and offset < 8:
            offset += 2
        else:
            going_down = False
            if offset != 0:
                offset -= 2
            else:
                shakes_left -= 1
                if shakes_left < 0:
                    break
                going_down, offset = True, 2
        scene.screen.scroll(0, offset)
    scene.screen.scroll(0, 0)


def sunspot_activity(scene, event):
    """Two suns flicker over the map: energy output goes up."""
    scene.bottom_message("SUNSPOT ACTIVITY")
    yield
    scene.top_message("ENERGY OUTPUT IS INCREASED")
    yield
    world_calls.apply_round_event(scene.colony, event)
    yield from scene.play_sample(SOUND_SUNSPOT)
    suns = [sun_flickers(scene, name) for name in ("sun_1", "sun_2")]
    while suns:
        yield
        suns = [sun for sun in suns if next(sun, StopIteration) is not StopIteration]
    yield from scene.show_production()
    yield from scene.wait(PAUSE_AFTER_MARKS)


def sun_flickers(scene, name):
    """One sun: after a short random delay it jumps to 36 random spots,
    7 frames each. Steps once per frame (the two suns take turns drawing
    random numbers, in the order they appeared)."""
    rng = scene.colony.rng
    for _ in range(rng.below(5) + 4 - 1):
        yield
    sun = MapObject("gfx_sunspot", 0, 0, 0)
    scene.objects[name] = sun
    left, right, _top, bottom = scene.layout.bounds    # 0x10, 0xE8, 0xD0 (or a bigger map's)
    for _ in range(36):
        sun.x = rng.below(right - left) + left
        sun.y = rng.below(bottom - 0x40) + 0x40
        for _ in range(7):
            yield
    del scene.objects[name]


# --- events that strike after the output is shown -------------------------

def pest_attack(scene, event):
    """Pests eat a food plot's harvest, mark by mark."""
    yield from scene.show_production()
    yield from scene.wait(PAUSE_AFTER_MARKS)
    before = {id(p): p.production for p in all_plots(scene.colony)}
    plot = world_calls.apply_round_event(scene.colony, event)
    if plot is None:
        return
    scene.bottom_message("    PEST ATTACK")
    yield
    x, y = plot_pixel_position(plot.column, plot.row)
    pest = MapObject("gfx_ship_leaving", 1, x + 1, y)
    scene.objects["pest"] = pest
    marks = before[id(plot)]
    bites_left = 6
    while marks > 0:
        yield from pest_chews(scene, pest)
        bites_left -= 1
        if bites_left == 0:
            break
        marks -= 1
        scene.redraw_plot(plot)
        for count in range(1, marks + 1):
            scene.draw_mark(plot, count)
    yield from pest_chews(scene, pest)
    yield from scene.play_sample(SOUND_QUAKE_AND_PESTS)
    del scene.objects["pest"]
    scene.redraw_plot(plot)


def pest_chews(scene, pest):
    for frame in (1, 2, 1, 3):
        pest.frame = frame
        yield from scene.wait(15)


def pirate_ship(scene, event):
    """Pirates land and take all the crystite (and the smithore, except on
    Tournament)."""
    yield from scene.show_production()
    yield from scene.wait(PAUSE_AFTER_MARKS)
    scene.bottom_message(" PIRATE SHIP")
    yield from scene.wait(10)
    yield from pirates_arrive(scene)
    taken = world_calls.apply_round_event(scene.colony, event)
    goods = list(taken) if isinstance(taken, (list, tuple, set)) else [taken]
    named = Good.CRYSTITE if Good.CRYSTITE in goods else goods[0]
    scene.top_message(" PIRATES TAKE ALL THE^" + GOOD_NAMES[named].center(16))
    yield
    for plot in reversed(all_plots(scene.colony)):
        if plot.outfit is not None and plot.outfit in goods:
            scene.redraw_plot(plot)
            yield from scene.wait(20)
    yield from scene.wait(30)
    yield from pirates_leave(scene)


PIRATE_TOUCHDOWN = [("gfx_pirate_ship_arrive", n) for n in range(1, 6)] + [("gfx_pirate_ship_leave", 0)]


def pirates_arrive(scene):
    ship = yield from fly_in(scene, graphic="gfx_pirate_ship_arrive", step_frames=3)
    yield from scene.play_sample(LANDING_SOUND)
    for _ in range(2):
        ship.x += 8
        yield from scene.wait(7)
    for graphic, frame in PIRATE_TOUCHDOWN:
        ship.graphic, ship.frame = graphic, frame
        ship.x += 8
        yield from scene.wait(7)
    del scene.objects["ship"]
    yield from scene.wait(7)


def pirates_leave(scene):
    dx, dy = scene.layout.town_offset
    ship = MapObject("gfx_pirate_ship_leave", 0, 0x70 + dx, SHIP_Y + dy)
    scene.objects["ship"] = ship
    yield from scene.wait(5)
    for graphic, frame in reversed(PIRATE_TOUCHDOWN):
        ship.graphic, ship.frame = graphic, frame
        ship.x -= 8
        yield from scene.wait(3)
    ship.graphic, ship.frame = "gfx_pirate_ship_arrive", 0
    while True:
        ship.x -= 8
        yield from scene.wait(3)
        if ship.x < -39:
            break
    yield from scene.play_sample(TAKEOFF_SOUND, TAKEOFF_FRAMES)
    del scene.objects["ship"]


def store_fire(scene, event):
    """The store burns down with all its stock."""
    yield from scene.show_production()
    yield from scene.wait(PAUSE_AFTER_MARKS)
    scene.bottom_message("FIRE IN STORE")
    yield
    scene.top_message("ALL THE STOCK IN^THE STORE IS LOST!")
    yield
    world_calls.apply_round_event(scene.colony, event)
    yield from scene.play_sample(SOUND_ACID_RAIN_AND_FIRE)
    dx, dy = scene.layout.town_offset
    flames = MapObject("gfx_grant_cursor", 1, 0x74 + dx, 0x89 + dy)
    scene.objects["fire"] = flames
    for _ in range(11):
        for frame in (1, 2, 1, 3):
            flames.frame = frame
            yield from scene.wait(5)
    del scene.objects["fire"]


HANDLERS = {
    "PEST_ATTACK": pest_attack,
    "PIRATE_SHIP": pirate_ship,
    "ACID_RAIN": acid_rain,
    "PLANETQUAKE": planetquake,
    "SUNSPOT": sunspot_activity,
    "METEORITE": meteorite,
    "RADIATION": radiation,
    "STORE_FIRE": store_fire,
}
