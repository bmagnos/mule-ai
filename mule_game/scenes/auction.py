"""The auction screens: goods auctions after production, land auctions.

The rules and the computer traders are in world/auction.py; this scene steps
an auction once per frame with the players' buttons, draws what it asks for
and plays its sounds.

    GoodsAuctionScene(app, good, on_done=None)
    LandAuctionScene(app, plot, on_done=None, seller=None)
    land_auction_scene(app)      # this round's land auctions, or None

When an auction is over the scene calls ``on_done()`` (by default the round
flow's ``continue_game``).

With a mod's 5-8 players (big_colony) the board is wider: a lane 48 pixels
(6 tiles) to the right for each, the price lines longer and the clock at
the board's right edge; players 5-8 in the extra sprite palettes.
"""
from __future__ import annotations

from typing import Callable

from .. import assets, config
from ..engine.scene import Scene
from ..engine.screen import player_sprite_palette
from ..world import auction as rules
from ..engine.input import Button
from ..world import planet
from ..world.model import Difficulty, Good
from . import town_sprites
from .map_view import MapScene

# The auction screen's colours: background palettes 0-3, then the players' sprite
# palettes (blue, green, magenta, red).
AUCTION_COLORS = [
    0x01, 0x0F, 0x2C, 0x2C, 0x01, 0x0F, 0x2C, 0x38, 0x01, 0x0F, 0x18, 0x10, 0x01, 0x0F, 0x26, 0x00,
    0x01, 0x0F, 0x21, 0x31, 0x01, 0x0F, 0x2A, 0x3A, 0x01, 0x0F, 0x24, 0x34, 0x01, 0x0F, 0x26, 0x36,
]

# Tournament collusion (a private deal): the backdrop turns $35 and the store's
# lines red (5:A95D); the traders left out are dimmed (5:AD52, their sprite
# colours 2-3 become $00 $10), the ones let in get their colours back (5:AD99).
COLLUSION_COLORS = [
    0x35, 0x0F, 0x15, 0x15, 0x35, 0x0F, 0x15, 0x05, 0x35, 0x0F, 0x18, 0x10, 0x35, 0x0F, 0x26, 0x00,
    0x35, 0x0F, 0x21, 0x31, 0x35, 0x0F, 0x2A, 0x3A, 0x35, 0x0F, 0x24, 0x34, 0x35, 0x0F, 0x26, 0x36,
]
PALETTES = {"auction": AUCTION_COLORS, "collusion": COLLUSION_COLORS}
DIMMED_TRADER = [0x00, 0x10]

PICTURES = {
    "store_crates": "pic_store_crates",
    "price_marker_blank": "pic_price_marker_blank",
    "label_money": "pic_text_money",
    "label_units": "pic_text_units",
    "label_traded": "pic_text_traded",
    "text_shortage": "pic_text_shortage",
    "text_surplus": "pic_text_surplus",
    "title_status": "pic_text_status_number",
    "title_auction": "pic_text_auction_number",
    "title_land": "pic_text_land_auction_number",
}
# (the land auction draws the same pictures)
GOOD_ICONS = ["pic_good_icon_food", "pic_good_icon_energy", "pic_good_icon_smithore", "pic_good_icon_crystite"]
GOOD_TITLES = ["pic_text_food", "pic_text_energy", "pic_text_smithore", "pic_text_crystite"]
GOOD_TITLE_COL = [0x0F, 0x0D, 0x0C, 0x0C]

# Status bars: the picture for a row holding 1..8 pixels of bar.
BAR_ROW = [f"pic_auction_bar_{pixels}px" for pixels in range(1, 9)]
BAR_BOTTOM_ROW = 0x13

# Price lines (20 cells wide from column 8), by the line's pixel row in its cell.
BID_LINE = [f"pic_price_line_bid_row{row}" for row in range(8)]
ASK_LINE = [f"pic_price_line_ask_row{row}" for row in range(8)]
BOTH_LINES_SAME = [f"pic_price_lines_together_row{row}" for row in range(8)]
# both lines in one cell: [lower line's pixel row][upper line's pixel row]
BOTH_LINES = {lower: [f"pic_price_lines_lower{lower}_upper{upper}" for upper in range(lower)]
              for lower in range(1, 8)}
LINE_COL = 8

STATUS_TEXTS = ["PREVIOUS AMOUNT", "    USAGE       ", "   SPOILAGE     ", "  PRODUCTION    "]
TIMER_COL = 0x1D
MESSAGE_LINE_COL = 2
SCREEN_BUILD_FRAMES = 16    # frames the original takes to build an auction screen
MAP_BUILD_FRAMES = 13       # frames the original's draw_map takes between land auctions

TRADER_X = rules.TRADER_X
STAND_UP, WALK_DOWN, WALK_UP = 2, 0, 2
LINE_WIDTH = 20                 # the price lines' pictures: 20 tiles from LINE_COL
LANE_COLUMNS = 6                # (a mod's players 5-8: the board is this much wider for each)
RIGHT_EDGE_COL = 0x1C           # the right good icon and the clock (0x1D) move with the board's edge
LANE_COPY_COLS = (0x18, 0x1C)   # the fourth lane's columns, copied for players 5-8 (palettes, tiles)


def extra_player_colors(color: int) -> list[int]:
    """Sprite palette of a mod's player colour 5-8 on the auction board (as the
    original's: dark blue, black, the colour, its pale shade)."""
    c = config.player_color(color)
    return [0x01, 0x0F, c, min(c + 0x10, 0x30)]


def _continue(app) -> None:
    from .rounds import continue_game
    continue_game(app)


class _AuctionScene(Scene):
    """What the goods and land auctions share: applying the auction's drawing."""

    def __init__(self, app, on_done: Callable[[], None] | None = None):
        super().__init__(app)
        self.on_done = on_done or (lambda: _continue(app))
        self.auction = None
        self.seats = max(4, len(app.colony.players)) if app.colony is not None else 4
        self.extra_cols = LANE_COLUMNS * (self.seats - 4)      # (0 in the original)
        self.bars = [0] * self.seats
        self.need_y = [None] * self.seats
        self.frame_count = 0
        self.frozen = 0                 # frames to stand still while a recording plays
        self.overrun = 0                # frames the last step ran on into

    def screen_tiles(self) -> tuple[int, int]:
        """The NES's 32 x 30; a lane wider for each of a mod's players 5-8."""
        return 32 + self.extra_cols, 30

    @property
    def pace_phase(self) -> str:
        """(For a mod's pace) a goods auction's status board: "auction_status"
        until its lines are all shown, then "auction_hold" (SHORTAGE / SURPLUS,
        the store's units); "auction_idle" while the clock runs fast;
        "auction" otherwise."""
        a = self.auction
        if a is None:
            return "auction"
        if a.phase == "status" and not a.land:
            return "auction_hold" if a.status_shown else "auction_status"
        return "auction_idle" if a.fast_clock else "auction"

    def update(self) -> None:
        # The auction steps once per tick of the original's frame counter: the
        # frames it stands still for (building a screen, playing a recording)
        # are the frames the counter misses, from the one the work starts on;
        # a step that runs on into the next frame makes the counter miss that.
        if self.overrun:
            self.overrun -= 1
            self.lagging = True
            return
        self._step()
        self.lagging = self.frozen > 0

    def _step(self) -> None:
        a = self.auction
        if a.done:
            return
        if self.frozen:
            # the original stops everything while it plays a recording
            self.frozen -= 1
            return
        a.frame(list(self.pads.now))
        self.frame_count += 1
        for e in a.take_events():
            self.apply(e)
        self.draw_sprites()
        if a.done:
            self.on_done()

    # ------------------------------------------------------------ the auction's drawing
    def apply(self, e: rules.Event) -> None:
        s = self.screen
        k, args = e.kind, e.args
        if k == "screen":
            s.visible = False
            s.resize(*self.screen_tiles())      # (the same but for a mod's players 5-8)
            s.clear()
            s.load_background_tiles("bg_auction")
            s.load_sprite_tiles("sprites_characters")
            s.full_screen("screen_blank_auction")
            if self.extra_cols:
                self.widen_board()
            self.bars = [0] * self.seats
            self.need_y = [None] * self.seats
            # building the screen kept the original busy (picture off) this long
            self.frozen += args[0] if args else SCREEN_BUILD_FRAMES
        elif k == "palette":
            s.set_colors(0, PALETTES.get(args[0] if args else "auction", AUCTION_COLORS))
            for color in range(4, self.seats):        # (a mod's players 5-8)
                s.set_palette(player_sprite_palette(color), extra_player_colors(color))
            s.visible = True
        elif k in ("figure_dim", "figure_restore"):
            # colours 2-3 of the trader's sprite palette (by the player's colour)
            color = int(self.colony.players[args[0]].color)
            if color >= 4:                            # (a mod's players 5-8)
                at = 4 * player_sprite_palette(color) + 2
                s.set_colors(at, DIMMED_TRADER if k == "figure_dim" else extra_player_colors(color)[2:])
                return
            at = 0x10 + 4 * color + 2
            s.set_colors(at, DIMMED_TRADER if k == "figure_dim" else AUCTION_COLORS[at:at + 2])
        elif k == "text":
            col, row, text = args
            s.text(col, row, text)
        elif k == "message":
            # the original's message printer starts each new line ('^') at column 2
            col, row, text = args
            for i, line in enumerate(text.split("^")):
                s.text(col if i == 0 else MESSAGE_LINE_COL, row + i, line)
        elif k == "number":
            col, row, value = args
            s.number(col, row, value, digits=5)
        elif k == "number_left":
            col, row, value = args
            s.text(col, row, str(value))
        elif k == "blank":
            col, row, count = args
            s.text(col, row, " " * count)
        elif k == "picture":
            name, col, bottom = args
            self.picture(PICTURES[name], col, bottom)
        elif k == "good":
            g = args[0]
            self.picture(GOOD_ICONS[g], 2, 3)
            self.picture(GOOD_ICONS[g], RIGHT_EDGE_COL + self.extra_cols, 3)
            self.picture(GOOD_TITLES[g], GOOD_TITLE_COL[g], 3)
        elif k == "status_text":
            col, row, line = args
            s.text(col, row, STATUS_TEXTS[line])
        elif k == "store_units":
            col, row, n = args
            s.text(col, row, "STORE HAS " + ("NO" if n == 0 else str(n)) + " UNIT" + ("" if n == 1 else "S"))
        elif k == "tile":
            col, row, tile = args
            if col > RIGHT_EDGE_COL:              # (the clock: at a wider board's edge)
                col += self.extra_cols
            s.put_tile(col, row, tile)
        elif k == "bar":
            self.bar(*args)
        elif k == "need_marker":
            p, y = args
            self.need_y[p] = y
        elif k == "line":
            self.line(*args)
        elif k == "overrun":
            self.overrun += args[0]
        elif k == "sound":
            name = args[0]
            self.audio.play_effect(name)
            try:
                # the frame the recording starts on counts too
                self.frozen += self.audio.frames_of(name) + 1
            except (KeyError, AttributeError):
                pass

    def widen_board(self) -> None:
        """(A mod's players 5-8) the board a lane wider for each: the fourth
        lane's columns copied to the right, its clock moved to the new edge."""
        s = self.screen
        first, last = LANE_COPY_COLS
        for k in range(1, self.seats - 3):
            to = first + LANE_COLUMNS * k
            s.tiles[:, to:to + last - first] = s.tiles[:, first:last]
            # (the palettes of the whole lane: its numbers reach into the 6th column)
            s.areas[:, to // 2:(to + LANE_COLUMNS) // 2] = s.areas[:, first // 2:(first + LANE_COLUMNS) // 2]
        edge = RIGHT_EDGE_COL + self.extra_cols
        s.tiles[:, edge:edge + 4] = s.tiles[:, RIGHT_EDGE_COL:RIGHT_EDGE_COL + 4]
        s.areas[:, edge // 2:edge // 2 + 2] = s.areas[:, RIGHT_EDGE_COL // 2:RIGHT_EDGE_COL // 2 + 2]

    def picture(self, name: str, col: int, bottom: int) -> None:
        """Pictures are placed by their bottom row, as in the original."""
        self.screen.picture(name, col, bottom - assets.picture(name).height + 1)

    def bar(self, p: int, height: int) -> None:
        """A status bar grew or shrank by one pixel."""
        col = rules.STATUS_BAR_COL[p]
        old, self.bars[p] = self.bars[p], height
        top = max(old, height)
        row = BAR_BOTTOM_ROW - (top - 1) // 8
        pixels = height - ((top - 1) // 8) * 8
        if pixels <= 0:
            self.screen.text(col, row, "  ")
        else:
            self.screen.picture(BAR_ROW[pixels - 1], col, row)

    def line(self, what: str, y: int, y2: int = 0, order: int = 0) -> None:
        s = self.screen
        if what == "erase":
            if y != 0xFF:
                s.text(LINE_COL, y >> 3, " " * (LINE_WIDTH + self.extra_cols))
            return
        if what == "low":
            name = BID_LINE[y & 7]
        elif what == "high":
            name = ASK_LINE[y & 7]
        else:
            a, b = max(y & 7, y2 & 7), min(y & 7, y2 & 7)
            name = BOTH_LINES_SAME[a] if a == b else BOTH_LINES[a][b]
        for col in range(LINE_COL + self.extra_cols, LINE_COL, -LINE_WIDTH):   # (a wider board: drawn on further)
            s.picture(name, col, y >> 3)
        s.picture(name, LINE_COL, y >> 3)

    # ------------------------------------------------------------ sprites
    def draw_sprites(self) -> None:
        s = self.screen
        s.clear_sprites()
        for p, need in enumerate(self.need_y):
            if need is not None:
                s.metasprite("gfx_status_bar", 0, rules.STATUS_BAR_COL[p] * 8, need)
        for p, t in enumerate(self.auction.traders):
            if not t.visible:
                continue
            player = self.colony.players[p]
            direction = WALK_DOWN if t.seller else WALK_UP
            name, frame, flip = town_sprites.player_street_graphic(
                player.species, direction, not t.still, self.frame_count)
            s.metasprite(name, frame, TRADER_X[p], t.y, player_sprite_palette(int(player.color)),
                         flip_x=flip)


class GoodsAuctionScene(_AuctionScene):
    """One goods auction: the status bars, declaring, trading."""

    @property
    def select_pauses(self) -> bool:
        """Select pauses where the original's loops read the controllers
        through its pausing input routine: while the status screen blinks
        SURPLUS/SHORTAGE, while the players declare, and while they trade
        (from the start signal on)."""
        a = self.auction
        if a is None:
            return False
        if a.phase == "trade":
            return a.jobs.alive(a.board_job)
        return a.phase in ("status", "declare")

    def __init__(self, app, good: Good | int, on_done: Callable[[], None] | None = None):
        super().__init__(app, on_done)
        self.good = Good(good)
        self.auction = rules.GoodsAuction(app.colony, int(good))


class LandAuctionScene(_AuctionScene):
    """One plot up for auction. ``seller`` is the Player selling it, or None when
    the colony sells it."""

    def __init__(self, app, plot, on_done: Callable[[], None] | None = None, seller=None):
        super().__init__(app, on_done)
        self.plot = plot
        self.seller = seller
        self.auction = rules.LandAuction(app.colony, plot, seller)


def land_auction_scene(app):
    """The land auctions after the land grant: plots players put up for sale,
    then (Standard and Tournament) the colony's plots. None if there are none."""
    colony = app.colony
    if not colony.land_for_sale and colony.difficulty is Difficulty.BEGINNER:
        return None
    return LandAuctionsScene(app)


class LandAuctionsScene(MapScene):
    """The map between land auctions, and the auctions one after another."""

    def __init__(self, app, on_done: Callable[[], None] | None = None):
        super().__init__(app)
        self.on_done = on_done or (lambda: _continue(app))
        self._auction_over = False

    def script(self):
        colony = self.colony
        # plots the players put up for sale at the land office (6:99B0)
        if colony.land_for_sale:
            for plot in list(colony.land_for_sale):
                yield from self.show_map()
                yield
                yield from self.press_all_buttons()
                yield                   # (the computers' values, then the auction)
                yield from self.run_auction(plot, plot.owner)
            yield from self.show_map()
        colony.land_for_sale = []
        if colony.difficulty is not Difficulty.BEGINNER:
            yield from self.colony_sales()
        else:
            yield
        self.on_done()

    def colony_sales(self):
        colony = self.colony
        yield
        free = len(colony.free_plots())
        planet.random_free_plot(colony)
        count = colony.rng.spread(1, colony.level) if free else 0
        if count == 0 or count >= 0x80:
            yield from self.show_map()
            yield from self.wait(3)
            yield
            self.top_message("NO NEW PLOTS FOR SALE.")
            yield from self.wait(60)
            return
        for _ in range(min(count, free)):
            plot = planet.random_free_plot(colony)
            if plot is None:
                break
            yield from self.show_map()
            yield from self.wait(6)
            yield from self.press_all_buttons()
            yield                       # (the computers' values, then the auction)
            auction = yield from self.run_auction(plot, None)
            if auction.winner < 0:
                break
        yield from self.show_map()
        yield
        self.screen.text(8, 3, "AUCTION IS OVER")
        yield from self.wait(60)

    @property
    def pace_phase(self) -> str:
        """(For a mod's pace) the auction's, between auctions "auction"."""
        inner = getattr(self, "_inner", None)
        return inner.pace_phase if inner is not None else "auction"

    def show_map(self):
        """The original's draw_map here keeps the picture off for 13 frames."""
        self.screen.visible = False
        self.draw_map()
        yield from self.wait(MAP_BUILD_FRAMES)
        self.screen.visible = True

    def press_all_buttons(self):
        """LAND FOR SALE / PRESS ALL PLAYER BUTTONS TO GO ON (bank 6 press_all_buttons):
        every human has to press A or B (a press: the button down now and not at the
        game's last reading of the pad); after 255 ticks of 12 frames (64 without
        humans) it goes on anyway."""
        humans = range(rules.human_count(self.colony))
        self.bottom_message("LAND FOR SALE")
        yield
        self.top_message("PRESS ALL PLAYER BUTTONS^TO GO ON.")
        yield from self.wait(6)
        ticks = 0xFF if humans else 0x40
        timer = 0x0C
        pressed = set()
        last_read = [0] * len(humans)        # (the inputs are cleared before)
        self.reading_buttons = True
        while True:
            yield
            for p in humans:
                now = self.pads.now[p] & (Button.A | Button.B)
                if now & ~last_read[p]:
                    pressed.add(p)
                last_read[p] = now
            timer -= 1
            if timer == 0:
                timer = 0x0C
                ticks -= 1
            if ticks == 0 or len(pressed) == len(humans):
                break
        self.reading_buttons = False

    def run_auction(self, plot, seller):
        """Show one plot's auction here (this scene draws it) until it is over."""
        scene = LandAuctionScene(self.app, plot, on_done=lambda: None, seller=seller)
        self.screen.resize(*scene.screen_tiles())     # (a mod's bigger colony: the board's size)
        self._inner = scene
        self.reading_buttons = True          # the land auction reads the pads every step
        while not scene.auction.done:
            scene.update()
            yield
        self.reading_buttons = False
        self._inner = None
        self.screen.clear_sprites()
        return scene.auction

    def draw(self) -> None:
        if getattr(self, "_inner", None) is None:
            super().draw()
