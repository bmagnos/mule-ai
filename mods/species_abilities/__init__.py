"""Species abilities: every species of the original gets one skill of its
own (in the original only the starting money differs). At strength "low"
(the default) / "high":

    MECHTRON   +1 / +2 energy from each energy M.U.L.E.     (a machine)
    GOLLUMER   +1 / +2 food from each food M.U.L.E.
    SPHEROID   +1 / +2 smithore from each smithore M.U.L.E.
    HUMANOID   +1 / +2 crystite from each crystite M.U.L.E. (too smart)
    PACKER     pays 25% / 50% less for a M.U.L.E.            (a trader)
    BONZOID    50% / 100% more winnings at the pub
    FLAPPER    good personal events pay 50% / 100% more     (lucky)
    LEGGITE    50% / 100% more for catching the wampus      (a hunter)

The extra units still stop at the most one M.U.L.E. makes (8; more with the
M.U.L.E. output mod). Species added by mods (Ness) have no skill. With
``computers`` off, only human players use their skills.
"""
from __future__ import annotations

from mule_game.modding import ModSetup
from mule_game.world.model import Good, Species

EXTRA_UNITS = {"low": 1, "high": 2}
PERCENT = {"low": 50, "high": 100}
MULE_DISCOUNT = {"low": 25, "high": 50}

# Who makes more of which good.
PRODUCERS = {Species.MECHTRON: Good.ENERGY, Species.GOLLUMER: Good.FOOD,
             Species.SPHEROID: Good.SMITHORE, Species.HUMANOID: Good.CRYSTITE}


def is_species(player, species: Species) -> bool:
    """``player`` is of the original's ``species`` (a mod's species never is)."""
    return type(player.species) is Species and player.species is species


class Abilities:
    """The adjust functions, for one setting of strength and computers."""

    def __init__(self, strength: str, computers: bool):
        self.units = EXTRA_UNITS[strength]
        self.percent = PERCENT[strength]
        self.discount = MULE_DISCOUNT[strength]
        self.computers = computers

    def skilled(self, player, species: Species) -> bool:
        return is_species(player, species) and (self.computers or not player.is_computer)

    def more(self, value: int, percent: int | None = None) -> int:
        return value + value * (self.percent if percent is None else percent) // 100

    # --- the adjust functions (see modding.ADJUSTABLE)
    def plot_output(self, units, colony, plot, good, owner_number, estimate):
        player = colony.players[owner_number]
        for species, produced in PRODUCERS.items():
            if good is produced and self.skilled(player, species):
                # the core's units are a byte (wrapped as the original adds);
                # the computer players' estimates may be fractional
                units = units + self.units
                return units & 0xFF if isinstance(units, int) else units
        return units

    def mule_price(self, price, colony, player):
        if self.skilled(player, Species.PACKER):
            return price - price * self.discount // 100
        return price

    def pub_winnings(self, win, colony, player):
        return self.more(win) if self.skilled(player, Species.BONZOID) else win

    def personal_event_money(self, amount, colony, player, event, bad):
        return self.more(amount) if not bad and self.skilled(player, Species.FLAPPER) else amount

    def wampus_reward(self, reward, colony, player):
        return self.more(reward) if self.skilled(player, Species.LEGGITE) else reward


def setup(mod: ModSetup) -> None:
    abilities = Abilities(mod.settings["strength"], mod.settings["computers"])
    for name in ("plot_output", "mule_price", "pub_winnings", "personal_event_money", "wampus_reward"):
        mod.adjust(name, getattr(abilities, name))
