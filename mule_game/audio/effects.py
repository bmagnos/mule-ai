"""Every sound effect the original makes, by descriptive name.

Almost all of them are digitized recordings (``assets/sound``), several used
for more than one thing.  The one synthesized effect is the wampus's tone.
Each entry says when the original plays it.  Recordings can also be played
by their file names (``"sound_19_meteorite"``, ``"speech_color_blue"``).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RecordedEffect:
    recording: str
    when: str


@dataclass(frozen=True)
class ToneEffect:
    """A single pulse-voice note with a decaying envelope."""
    period: int          # pitch: CPU clock / (16 * (period + 1)) Hz
    duty: int            # 0-3: 12.5 %, 25 %, 50 %, 75 %
    decay_rate: int      # envelope: one step down every (rate + 1) quarter frames
    length_index: int    # how long the note may sound at most (half frames, see LENGTH_COUNTS)
    when: str

    @property
    def frames(self) -> int:
        """Until the envelope has decayed from 15 to 0."""
        quarter_frames = 1 + 15 * (self.decay_rate + 1)
        return -(-quarter_frames // 4)


DOOR_OPEN = "sound_17_ship_takeoff_and_shop_door_open"
DOOR_CLOSE = "sound_18_ship_landing_and_shop_door_close"
CHIME = "sound_13_auction_and_outfit"
BUZZ = "sound_14_auction_and_shop_door"

EFFECTS: dict[str, RecordedEffect | ToneEffect] = {
    # town
    "shop_door_open": RecordedEffect(DOOR_OPEN, "the player walks into a shop"),
    "shop_door_close": RecordedEffect(DOOR_CLOSE, "the player walks out of a shop"),
    "mule_bought": RecordedEffect("sound_21_radiation", "a M.U.L.E. is bought in the corral"),
    "mule_returned": RecordedEffect("sound_21_radiation", "a M.U.L.E. is sold back in the corral"),
    "mule_outfitted": RecordedEffect(CHIME, "an outfit is paid for (4 frames after the screen shows it)"),
    "not_enough_money": RecordedEffect(BUZZ, "NOT ENOUGH MONEY in an outfitter (4 frames after the message)"),
    # auctions
    "goods_auction_start": RecordedEffect(CHIME, "a goods auction begins, 60 frames after its clock starts"),
    "auction_units_traded": RecordedEffect(CHIME, "UNITS TRADED appears on the bottom line of a goods auction"),
    "land_auction_start": RecordedEffect(CHIME, "a land auction begins, 60 frames after the traders appear"),
    "plot_sold": RecordedEffect(CHIME, "a land auction ends with SALE PRICE (a player bought the plot)"),
    "plot_not_sold": RecordedEffect(BUZZ, "a land auction ends with nobody buying"),
    # random events
    "sunspot": RecordedEffect("sound_15_sunspot", "sunspot activity event"),
    "planetquake": RecordedEffect("sound_16_planetquake_and_pests", "planetquake event"),
    "pest_attack": RecordedEffect("sound_16_planetquake_and_pests", "pest attack event"),
    "acid_rain": RecordedEffect("sound_20_acid_rain_and_store_fire", "acid rain storm event"),
    "store_fire": RecordedEffect("sound_20_acid_rain_and_store_fire", "fire in the store event"),
    "radiation": RecordedEffect("sound_21_radiation", "radiation event: when the radiation appears, and again when it has gone"),
    "meteorite": RecordedEffect("sound_19_meteorite", "meteorite strike event"),
    "pirate_ship_arrive": RecordedEffect(DOOR_CLOSE, "space pirates land"),
    "pirate_ship_leave": RecordedEffect(DOOR_OPEN, "space pirates take off"),
    "ship_landing": RecordedEffect(DOOR_CLOSE, "the colony ship lands (game start)"),
    "ship_leaving": RecordedEffect(DOOR_OPEN, "the colony ship takes off"),
    # the wampus
    "wampus_appear": ToneEffect(period=0xE0, duty=2, decay_rate=4, length_index=1,
                                when="the wampus shows itself on a mountain"),
}
