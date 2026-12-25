"""What a development turn shares between the map and the town, and every
call it makes into the world.

* ``TurnState``: the player's turn in progress (time left, the M.U.L.E. in
  tow, a pending land-office or assay errand, how they left town). The map
  part (development.py) and the town part (town.py) hand it to each other.
* The messages the turn prints, by the original's message numbers.
* The rules the turn applies (pub winnings, wampus reward, time from food,
  walking time charged to computer players). Each tries the rules agent's
  function in ``world/`` first and otherwise does what the original does, so
  integrating is a one-line change here.

Times are in the original's turn-time units: a full turn is 127 (117 plus 10).
On the map the clock takes 2 units every 61 frames; in town one unit of town
time (= 2 turn units) lasts 60 frames.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum

from .. import config, modding
from ..world.model import Colony, Good, Player, Plot

# ----------------------------------------------------------------- times
FULL_TURN_TIME = 0x75          # 117 units before the 10 everybody gets on top
TURN_TIME_BONUS = 0x0A
TOWN_SECOND = 60               # frames per unit of town time
MAP_TICK = 0x3C                # the map clock counts 60 down to 0, then ticks (61 frames)
MAX_TIMER_BAR = 0x40           # the clock bar is at most 64 pixels tall

OUTFIT_PRICES = config.by_good(config.rules()["store"]["outfit_price"])   # 25 50 75 100
PUB_MAXIMUM = 250


class Errand(IntEnum):
    """A pending office visit: the player marks a plot on the map and comes
    back (the original keeps these as event numbers 5 and 6)."""
    LAND_SALE = 5
    ASSAY = 6


class TownExit(IntEnum):
    """How the player left town (and so where they come out on the map, and
    which end of the street they start at next time)."""
    RIGHT = 0
    LEFT = 1
    PUB = 2


@dataclass
class TurnState:
    """One player's development turn while it is being played."""
    player: Player
    turn_time: int = 0                  # turn-time units left; below 0 = run out
    leading_mule: bool = False          # a M.U.L.E. follows the player
    outfit: Good | None = None          # what the led M.U.L.E. is outfitted for
    errand: Errand | None = None        # office visit pending (never while leading)
    marked_plot: Plot | None = None     # plot pressed on last (sold/assayed at the office)
    marked_this_trip: bool = False      # a second mark gets "1 PLOT PER TRIP"
    town_exit: TownExit = TownExit.RIGHT
    walk_direction: int = 1             # last walking direction bits (1 right, 2 left, 4 down, 8 up)
    gambled: int | None = None          # pub winnings, if the turn ended at the pub
    time_ran_out: bool = False
    wampus_catches: int = 0             # times the wampus was caught this turn
    log: list = field(default_factory=list)   # (frame, what, details) for tests and tools
    clock_carry: float = 0.0            # (a mod's turn_clock) a frame's fraction carried over

    def note(self, frame: int, what: str, **details) -> None:
        self.log.append((frame, what, details))

    def clock_steps(self, colony, scene) -> int:
        """Frames the turn's clock (the map's or the town's) counts this frame:
        1, unless a mod's ``turn_clock`` says otherwise (its fractions carried
        over from frame to frame)."""
        rate = modding.adjusted("turn_clock", 1, colony, self.player, scene)
        if rate == 1 and not self.clock_carry:
            return 1
        self.clock_carry += max(0.0, float(rate))
        steps = int(self.clock_carry)
        self.clock_carry -= steps
        return steps

    def sync_player(self) -> None:
        """Keep the shared Player fields up to date for other screens."""
        self.player.leading_mule = self.leading_mule
        self.player.has_mule = self.outfit if self.leading_mule else None


# ----------------------------------------------------------------- messages
def _slots(text_name: str) -> list[str]:
    """The original prints these lists by number: each message takes one or
    more 17-byte slots (16 characters and an end mark)."""
    out: list[str] = []
    for s in config.text(text_name):
        out.append(s)
        out.extend([""] * ((len(s) + 1 + 16) // 17 - 1))
    return out


MAP_MESSAGES = _slots("map_messages")      # the map's top line
STORE_MESSAGES = _slots("store_messages")  # the town's pop-ups


def map_message(number: int) -> str:
    """Top-line message ``number`` (1-based, as the original numbers them)."""
    return MAP_MESSAGES[number - 1]


def store_message(number: int) -> str:
    return STORE_MESSAGES[number - 1]


class Msg(IntEnum):
    """Message numbers (the same in the map's and the town's lists)."""
    NEED_A_MULE = 1
    NO_MULES_ALLOWED = 2
    NOT_ENOUGH_MONEY = 3
    NO_MULES_LEFT = 4
    NOT_YOUR_PLOT = 6
    NEED_SOIL_SAMPLE = 8
    NO_PLOT_MARKED = 9
    TIME_HAS_RUN_OUT = 10
    MARK_PLOT_TO_SELL = 13
    GET_SOIL_SAMPLE = 14
    THEN_COME_BACK = 15
    MARKED_FOR_SALE = 16
    SAMPLE_READY_TO = 17
    RETURN_TO_OFFICE = 18
    TRANSFERING_MULE = 19
    FOOD_SHORTAGE = 22
    ONE_PLOT_PER_TRIP = 25
    MULE_INSTALLED = 26
    NO_MINING_IN_THE = 27
    RIVER_VALLEY = 28
    MUST_OUTFIT_MULE = 29


_TEXT_7 = {s.strip(): s for s in config.text("announcements")}
DEVELOPMENT_TITLE = _TEXT_7["DEVELOPMENT #"]
COMPUTER_TURN = _TEXT_7["COMPUTER IS TAKING ITS TURN."]
PRESS_TO_START = _TEXT_7["PRESS YOUR BUTTON TO START."]
PRESS_TO_RESUME = _TEXT_7["PRESS YOUR BUTTON TO RESUME."]
PUB_WON = _TEXT_7["WON $"]
PUB_GAMBLING = _TEXT_7["GAMBLING!"]
WAMPUS_CAUGHT = _TEXT_7["YOU CAUGHT THE MOUNTAIN WAMPUS!  HE GAVE YOU HIS TREASURE CHEST ($"]
WAMPUS_FREE = _TEXT_7[") TO LET HIM GO FREE AGAIN."]
CRYSTITE_FOUND_MAP = _TEXT_7["CRYSTITE FOUND IN PLOT."]
CRYSTITE_LEVELS_MAP = ["NO", "LOW", "MEDIUM", "HIGH"]

_STORE_TEXT = config.text("store_messages")
OUTFIT_NAMES = {g: _STORE_TEXT[28 + int(g)] for g in Good}       # "     FOOD       " ...
TO_OUTFIT_MULE_FOR = _STORE_TEXT[33]
LAND_WILL_BE_SOLD = _STORE_TEXT[34]
CRYSTITE_LEVELS_STORE = _STORE_TEXT[35:39]                       # "   NO  " .. "  HIGH "
CRYSTITE_FOUND_STORE = _STORE_TEXT[39]

CORRAL_BUY = config.text("corral_buy")[0]
CORRAL_RETURN = config.text("corral_return")[0]
CORRAL_EXIT = config.text("corral_exit")[0]
CORRAL_MONEY = config.text("corral_money")[0]
CORRAL_BLANK = config.text("corral_blank_line")[0]


# ----------------------------------------------------------------- randomness
def random_byte(colony: Colony) -> int:
    """One draw of the original's generator."""
    return colony.rng.next_byte()


def random_below(colony: Colony, n: int) -> int:
    """A draw scaled to 0..n-1 (n taken as a byte; 0 gives 0, still one draw)."""
    return colony.rng.below(n & 0xFF)


# ----------------------------------------------------------------- rules
def round_index(colony: Colony) -> int:
    """Pub and wampus tables are indexed by round / 4 (rounds counted from 1,
    like the original's round counter during play)."""
    return min(colony.round >> 2, 3)


def starting_turn_time(colony: Colony, player: Player) -> tuple[int, bool]:
    """(turn time, food shortage?): a full turn is 117 units; a player short
    of food gets food * 117 / need; everybody then gets 10 more
    (world.turn.development_time)."""
    from ..world import turn
    return turn.development_time(colony, player), turn.has_food_shortage(colony, player)


def pub_winnings(colony: Colony, player: Player, turn_time: int) -> int:
    """Gambling at the pub ends the turn: a random amount below twice the
    time left plus the round's bonus; pays the player (world.events.gamble)."""
    from ..world import events
    return events.gamble(colony, player, turn_time)


def wampus_reward(colony: Colony, player: Player) -> int:
    """Catching the mountain wampus pays 100, 200, 300 or 400 by round
    (world.events.catch_wampus)."""
    from ..world import events
    return events.catch_wampus(colony, player)


def outfit_price(colony: Colony, good: Good) -> int:
    price = colony.store.outfit_price.get(good, 0)
    return price or OUTFIT_PRICES[good]


def personal_event(colony: Colony, player: Player) -> str:
    """The player's personal event at the start of the turn (good or bad
    luck, applied by the rules); its message text, or "" when none."""
    from ..world import events
    result = events.personal_event(colony, player)
    if not result:
        return ""
    return result if isinstance(result, str) else getattr(result, "text", str(result))


def put_up_for_sale(colony: Colony, plot: Plot) -> None:
    """The land office puts a marked plot up for the next land auction."""
    if plot not in colony.land_for_sale:
        colony.land_for_sale.append(plot)


def assay(plot: Plot) -> int:
    """The assay office reads the plot's crystite level (0-3); from now on
    the colony knows it."""
    plot.crystite_survey = plot.crystite
    plot.crystite_guess = False
    return min(plot.crystite, 3)


def distance_to_town(plot: Plot) -> int:
    """Steps from town used to charge a computer player's time: columns from
    the river, or twice the rows from the middle row, whichever is more (one
    more on the river column)."""
    dc = abs(plot.column - plot.shape.town_column)
    distance = max(dc, abs(plot.row - plot.shape.town_row) * 2)
    return distance + 1 if dc == 0 else distance


def walk_time(plot: Plot, base: int) -> int:
    """Time a computer player is charged for a trip to ``plot``: ``base``
    (25 to install a M.U.L.E., 10 to take a sample) + 4 per step."""
    return base + 4 * distance_to_town(plot)


INSTALL_WALK, ASSAY_WALK = 0x19, 0x0A


def start_computer_turn(colony: Colony, player: Player) -> None:
    """Tell the AI (world.ai) a computer player's development turn begins."""
    from ..world import ai
    ai.start_computer_turn(colony, player)


def computer_weighs_mules(colony: Colony, player: Player, turn_time: int) -> bool:
    """Will the computer player's next move weigh up M.U.L.E.s (world.ai)?"""
    from ..world import ai
    return ai.weighs_mules(colony, player, turn_time)


def next_computer_action(colony: Colony, player: Player, turn_time: int):
    """The computer player's next development move, already applied to the
    world (world.ai.next_development_action: .kind "install"/"assay", .plot,
    .outfit, .time_cost), or None when it is done."""
    from ..world import ai
    return ai.next_development_action(colony, player, turn_time)


def owns_a_plot(colony: Colony, player: Player) -> bool:
    return any(p.owner is player for p in colony.all_plots())


def mountains(colony: Colony) -> list[tuple[Plot, int]]:
    """The ten mountain drawings in the original's order (row by row, the one
    left of the river first): (plot, drawing 0-4)."""
    return [(p, p.mountain_picture) for p in colony.all_plots() if p.mountain_picture is not None]


def is_mountain(plot: Plot) -> bool:
    return plot.mountain_picture is not None


# ----------------------------------------------------------------- sound
# Effects by the audio package's names (README, Audio): the town's only
# sounds. Each is a recording, and the original stands still while one plays.
SHOP_DOOR_OPEN, SHOP_DOOR_CLOSE = "shop_door_open", "shop_door_close"
MULE_BOUGHT, MULE_RETURNED = "mule_bought", "mule_returned"
MULE_OUTFITTED, NOT_ENOUGH_MONEY = "mule_outfitted", "not_enough_money"
WAMPUS_APPEAR = "wampus_appear"
COLOR_SPEECH = ["speech_color_blue", "speech_color_green", "speech_color_magenta", "speech_color_red"]
SPECIES_SPEECH = ["speech_species_mechtron", "speech_species_gollumer", "speech_species_packer",
                  "speech_species_bonzoid", "speech_species_spheroid", "speech_species_flapper",
                  "speech_species_leggite", "speech_species_humanoid"]


def species_speech(species) -> str:
    """The recording of a species' name ("" if it has none: a mod's species
    may not, and then nothing is said)."""
    from .. import modding
    added = modding.mod_species(species)
    if added is not None:
        return added.speech or ""
    return SPECIES_SPEECH[int(species)]


def play_effect(app, name: str) -> int:
    """Play an effect; returns how many frames the original stood still for
    it (0 when the audio can't tell)."""
    if app.audio is None:
        return 0
    app.audio.play_effect(name)
    frames_of = getattr(app.audio, "frames_of", None)
    try:
        return int(frames_of(name)) if frames_of is not None else 0
    except (KeyError, ValueError, TypeError, NotImplementedError):
        return 0


def play_speech(app, name: str) -> int:
    """Play a speech recording; returns the frames the original stands still.
    An empty name says nothing."""
    if app.audio is None or not name:
        return 0
    app.audio.play_speech(name)
    try:
        return int(app.audio.frames_of(name))
    except (AttributeError, KeyError, ValueError, TypeError, NotImplementedError):
        return 0


def play_song(app, name: str) -> None:
    if app.audio is not None:
        app.audio.play_song(name, loop=False)


def song_playing(app, name: str) -> bool:
    return app.audio is not None and app.audio.is_playing(name)
