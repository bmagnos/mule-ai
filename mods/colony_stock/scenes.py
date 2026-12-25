"""The colony stock's screens: the share auction (drawn by the game's own
auction scene) and the BANK in town.

The BANK is a building in the town's row, after the pub (``BankDoor``;
the street a building longer, the land and assay offices one along): walk
up into its door like any other (no M.U.L.E.s allowed). Inside, the clock
keeps running (as in the corral):

    Up / Down      choose a line: a loan over 2, 4 or 6 rounds (each shows
                   its rate; the one under the arrow its installment above),
                   REPAY (with a loan), EXIT
    Left / Right   the amount to borrow, in $50 steps (up to the credit left)
    A              take that loan / repay / leave
    B              leave
"""
from __future__ import annotations

from mule_game import modding
from mule_game.engine.input import Button
from mule_game.scenes.auction import RIGHT_EDGE_COL, GoodsAuctionScene, _AuctionScene
from mule_game.scenes.town import CORRAL_LOAD_FRAMES, SHORT_POPUP_TIME
from mule_game.scenes.town_world import NOT_ENOUGH_MONEY
from mule_game.world import auction as A

from . import bank as B
from . import market as M

WIDTH = 32


# ---------------------------------------------------------------- the share auction
class ShareAuctionScene(GoodsAuctionScene):
    """The share auction on the goods auctions' board."""

    def __init__(self, app, auction, on_done=None):
        _AuctionScene.__init__(self, app, on_done)
        self.good = None
        self.auction = auction
        self.starts_at_once = True          # (straight on from the energy auction)
        self.news = (M.START_PRICE, 0, "", None)

    def apply(self, e) -> None:
        k, args = e.kind, e.args
        s = self.screen
        if k == "good":
            s.text(9, 3, "COLONY  SHARES")
            s.text(3, 3, "$")
            s.text(RIGHT_EDGE_COL + self.extra_cols + 1, 3, "$")
        elif k == "share_news":
            self.news = args
        elif k == "status_text":
            col, row, line = args
            if line == A.LINE_PREVIOUS:
                s.text(10, row, "SHARES HELD")
            else:
                price, change, news, rate = self.news
                move = "UP" if change > 0 else "DOWN" if change < 0 else "SAME"
                text = f"PRICE ${price} {move}" + (f" ${abs(change)}" if change else "")
                wide = 28 + self.extra_cols              # (the board's width: wider for 5-8 players)
                s.text(2, row, text.center(wide))
                s.text(2, row + 1, news.center(wide)[:wide])
                if rate is not None:
                    s.text(2, row + 2, f"BANK RATE {rate}% A ROUND".center(wide))
        elif k == "blank" and args[1] == 0x1B:
            super().apply(e)
            s.text(2, 0x1C, " " * (28 + self.extra_cols))
            s.text(2, 0x1D, " " * (28 + self.extra_cols))
        elif k == "store_units":
            col, row, n = args
            s.text(col, row, "STORE HAS " + ("NO" if n == 0 else str(n)) + " SHARE" + ("" if n == 1 else "S"))
        else:
            super().apply(e)


# ---------------------------------------------------------------- the bank
class BankDoor(modding.ModTownDoor):
    """The BANK: a building in the row after the pub (the land and assay
    offices one along), entered like the others by walking up into its
    door; no M.U.L.E.s allowed. Inside it is laid out like the corral: the
    bank's news at the top, the HAVE line, the choices at column 11 with
    the arrow, a message in place of the HAVE line for a moment."""
    id = "bank"
    name = "BANK"
    after = "pub"
    sign = ("COLONY", "BANK")
    TOP_ROW, INFO_ROW, MONEY_ROW, ITEM_ROW, ITEM_COL = 3, 6, 17, 19, 11
    INPUT_WAIT = 0x0C

    def __init__(self, settings: dict):
        self.settings = settings
        self.percent = int(settings.get("credit", 50))
        self.level = B.RATE_LEVELS.get(settings.get("rates", "normal"), 5)
        self.crash = int(settings.get("crash", 50))
        self.funds = B.FUNDS_SHARES.get(settings.get("funds", "normal"), B.FUNDS_SHARES["normal"])

    # ------------------------------------------------------------ the visit
    def visit(self, town, door: int):
        colony, player = town.colony, town.player
        m = M.market(colony, self.crash, self.level)
        m.funds_share = self.funds
        yield from town.open_door(door)
        town.popup_screen(CORRAL_LOAD_FRAMES, pause_clock=False)
        amount = self.start_amount(colony, m, player)
        cursor = 0
        shown = 0                                   # frames the message has left
        while True:
            items = self.items(colony, m, player)
            cursor = min(cursor, len(items) - 1)
            self.draw_menu(town, m, player, items, amount, cursor)
            if shown:
                self.draw_message(town, message)
            town.corral_cursor_y = 8 * (self.ITEM_ROW + 2 * cursor) + 8
            yield from town.wait(self.INPUT_WAIT)
            pads, pad = town.pads, town.pad
            while True:
                if shown:                           # (the message gives way to the HAVE line)
                    shown -= 1
                    if not shown:
                        self.draw_money(town, player, amount)
                pressed = town.read_buttons()
                moved = [b for b in (Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT) if pads.held(pad, b)]
                if pressed or moved:
                    break
                yield
            if pressed & Button.B:
                break
            if not pressed:
                shown = 0                           # (a move puts the HAVE line back)
                if Button.UP in moved:
                    cursor = (cursor - 1) % len(items)
                elif Button.DOWN in moved:
                    cursor = (cursor + 1) % len(items)
                elif Button.LEFT in moved:
                    amount = max(B.STEP, amount - B.STEP)
                elif Button.RIGHT in moved:
                    amount = min(max(B.STEP, B.headroom(colony, m, player, self.percent) // B.STEP * B.STEP),
                                 amount + B.STEP)
                continue
            kind, term = items[cursor]
            if kind == "leave":
                break
            if kind == "borrow":
                loan = B.borrow(colony, m, player, amount, term, self.percent)
                if loan is None:
                    if B.behind(m, player):
                        message = "PAY WHAT IS DUE FIRST"
                    elif B.credit_room(colony, m, player, self.percent):
                        message = "NO FUNDS TO LEND"
                    else:
                        message = "NO MORE CREDIT"
                    town.sound(NOT_ENOUGH_MONEY)
                else:
                    message = f"BORROWED ${loan.balance}"
                    town.state.note(town.app.frame, "loan", amount=loan.balance, rounds=loan.rounds,
                                    rate=loan.rate)
                    amount = self.start_amount(colony, m, player)
            else:
                paid = B.repay(m, player)
                if paid:
                    message = f"REPAID ${paid}"
                    town.state.note(town.app.frame, "repay", amount=paid)
                else:
                    message = "NOT ENOUGH MONEY"
                    town.sound(NOT_ENOUGH_MONEY)
            shown = SHORT_POPUP_TIME          # (like the corral's: in place of the HAVE line a while)
        town.corral_cursor_y = None
        town.draw_street()
        yield from town.close_door(door)

    def draw_money(self, town, player, amount) -> None:
        """The HAVE line (as the corral's) with the amount to borrow."""
        s = town.screen
        s.text(0, self.MONEY_ROW, " " * WIDTH)
        s.text(2, self.MONEY_ROW, f"HAVE ${player.money}")
        s.text(15, self.MONEY_ROW, f"LOAN < ${amount} >")

    def draw_message(self, town, message) -> None:
        town.screen.text(0, self.MONEY_ROW, " " * WIDTH)
        town.screen.text(2, self.MONEY_ROW, message)

    def start_amount(self, colony, m, player) -> int:
        room = B.headroom(colony, m, player, self.percent) // B.STEP * B.STEP
        return max(B.STEP, min(room, 500))

    def items(self, colony, m, player) -> list:
        out = [("borrow", term) for term in B.terms(colony)]
        if B.owed(m, player):
            out.append(("repay", 0))
        out.append(("leave", 0))
        return out

    def draw_menu(self, town, m, player, items, amount, cursor=0) -> None:
        s = town.screen
        colony = town.colony
        for row in range(2, 28):
            s.text(0, row, " " * WIDTH)
        owed = B.owed(m, player)
        room = B.headroom(colony, m, player, self.percent)
        rate = B.player_rate(colony, m, player)
        s.text(10, self.TOP_ROW, "COLONY BANK")
        lines = [f"YOUR RATE {rate}% A ROUND"]
        if owed:
            due = sum(loan.installment for loan in B.loans(m, player))
            lines += [f"YOU OWE ${owed}", f"YOU PAY ${due} A ROUND"]
        else:
            lines.append("YOU OWE NOTHING")
        funds = B.funds_left(colony, m)
        if B.behind(m, player):
            lines.append("A LOAN IS BEHIND")
        elif funds <= 0:
            lines.append("NO FUNDS TO LEND")
        else:
            lines.append(f"YOU MAY BORROW ${room}")
        for k, line in enumerate(lines):
            s.text(2, self.INFO_ROW + 2 * k, line)
        if 0 < funds < B.credit_room(colony, m, player, self.percent) and not B.behind(m, player):
            s.text(2, self.INFO_ROW + 2 * len(lines) - 1, f"THE BANK HAS ${funds} LEFT")
        kind, term = items[min(cursor, len(items) - 1)]
        if kind == "borrow":                    # (the loan under the arrow)
            each = B.installment(amount, B.term_rate(m, term, rate), term)
            s.text(2, self.MONEY_ROW - 2, f"PAY ${each} A ROUND")
        elif kind == "repay":
            s.text(2, self.MONEY_ROW - 2, f"PAY BACK ${min(owed, max(0, player.money))} NOW")
        self.draw_money(town, player, amount)
        for k, (kind, term) in enumerate(items):
            r = self.ITEM_ROW + 2 * k
            if kind == "borrow":
                s.text(self.ITEM_COL, r, f"{term} ROUNDS AT {B.term_rate(m, term, rate)}%")
            elif kind == "repay":
                s.text(self.ITEM_COL, r, "REPAY")
            else:
                s.text(self.ITEM_COL, r, "EXIT")
