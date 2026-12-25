"""Which Python functions the C code mirrors, and the source each was
mirrored from: a mirrored function whose source has changed since (its
fingerprint differs) is no longer used in C - the C engine then leaves that
strategy to Python (and says so once), so an edit to the Python reference
never silently plays a different game in C. After mirroring the change in C
(traders.c / planner.c), update the fingerprint here:

    python -m mule_game.sim.c_engine.mirrors      (prints the current ones)
"""
from __future__ import annotations

import hashlib
import importlib
import inspect
import sys

# "module:qualname" -> sha1 of the function's source (whitespace at line ends dropped)
MIRRORED = {
    "mods.ai_personalities.strategies.strategy:GenomeStrategy.goods_move": "8d09d6264c647bea",
    "mods.ai_personalities.strategies.strategy:GenomeStrategy._sell": "28c536caec3ae8d4",
    "mods.ai_personalities.strategies.strategy:GenomeStrategy._buy": "7550f013420b198e",
    "mods.ai_personalities.strategies.strategy:GenomeStrategy.land_auction_move": "04df95aa9bafd8d7",
    "mods.ai_personalities.strategies.strategy:GenomeStrategy._rival_limit": "6aca1517ef362cc9",
    "mods.ai_personalities.strategies.strategy:price_at": "eebbbfb58c5be6a4",
    "mods.ai_personalities.strategies.helper:HelperStrategy._sell": "50085081da3c70bf",
    "mods.smart_ai:SmartComputer.goods_move": "03fd33a6bbf73ad6",
    "mods.smart_ai:SmartComputer.land_auction_move": "1d172c9c6179ffad",
    "mods.smart_ai.goods_auction:GoodsTrader.move": "1beb9e942a283864",
    "mods.smart_ai.goods_auction:GoodsTrader._sell": "8ef01dc0e2efbcbe",
    "mods.smart_ai.goods_auction:GoodsTrader._buy": "cdb96703704d76e4",
    "mods.smart_ai.goods_auction:GoodsTrader._first_squeezer": "f17ed4a830768169",
    "mods.smart_ai.goods_auction:ShortageSqueeze.target": "8370258260f5f990",
    "mods.smart_ai.goods_auction:price_at": "f492b0d9788d0096",
    "mods.smart_ai.land_auction:LandBluff.move": "9f7a7d3257ec6005",
    "mods.smart_ai.land_auction:LandBluff._lead": "85b5ddb94bc90040",
    "mods.smart_ai.land_auction:LandBluff._drop": "c027a6da65adebdf",
    "mods.smart_ai.planner:Farm.per_round": "ac1a9b3f2b607653",
    "mods.smart_ai.planner:Farm.cost": "84b4d8b1d22932bd",
    "mods.smart_ai.planner:Farm.value": "56a12f4386cd4ce1",
    "mods.smart_ai.planner:Farm.climb": "40b6e67a880a9a10",
    "mods.smart_ai.planner:Farm.plan": "84c64f630f98d7b7",
    "mods.ai_personalities.strategies.valuation:expected_units": "3a4c982adcbdd03b",
    "mods.ai_personalities.strategies.valuation:Needs.food_short": "42e55b09cc1e0393",
    "mods.ai_personalities.strategies.valuation:Needs.energy_short": "e2273e476e87ccab",
    "mods.ai_personalities.strategies.valuation:forecast_price": "c0bf97ca3e2dfa24",
    "mods.ai_personalities.strategies.valuation:surplus_unit_price": "8aad5e8b736d3d65",
    "mods.ai_personalities.strategies.valuation:unit_values": "4c107266fa6e000e",
    "mods.ai_personalities.strategies.valuation:mule_value_per_round": "9c7e777d5277b1c0",
    "mods.ai_personalities.strategies.valuation:best_use": "67eed4b06edde0bd",
    "mods.ai_personalities.strategies.valuation:plot_worth": "fe8abf8f2ab4f6ee",
    "mods.ai_personalities.strategies.valuation:layout_bonus": "1b3070fea138de97",
    "mods.ai_personalities.strategies.valuation:can_mine": "bafd150c85e96ad9",
    "mods.ai_personalities.strategies.valuation:expected_price": "77a74620d014f027",
    "mods.ai_personalities.strategies.valuation:rounds_left": "609fe0f26b8190b0",
    "mods.ai_personalities.strategies.valuation:owned_by": "529ec6ab1c9b5d3b",
    "mule_game.world.store:supply_and_demand_price": "8c1877504aad536a",
    "mule_game.world.store:capped_price": "cb1c8ae42b35c571",
    "mods.smart_ai.crystite:expected_level": "c4c28547ad25441e",
    "mods.smart_ai.valuation:expected_units": "f3b46e88f1d983d9",
    "mods.smart_ai.valuation:clamp": "9da781ca5a3c541e",
    "mods.smart_ai.valuation:crystite_base": "ef2b9bec712d3102",
    "mods.smart_ai.valuation:learning_spillover": "deb634034f701a38",
    "mods.smart_ai.valuation:Needs.food_short": "428b65b32ec924de",
    "mods.smart_ai.valuation:Needs.energy_short": "bcbb111b41140a1b",
    "mods.smart_ai.valuation:surplus_unit_price": "2f4df171e7c36554",
    "mods.smart_ai.valuation:unit_values": "fae18fe521e4e004",
    "mods.smart_ai.valuation:crystite_unit_worth": "eb4a99441de129ca",
    "mods.smart_ai.valuation:mule_value_per_round": "bc49958caac9558b",
    "mods.smart_ai.valuation:best_use": "b3f50b249a05e409",
    "mods.smart_ai.valuation:plot_worth": "aced40b2ea5479a2",
    "mods.smart_ai.valuation:can_mine": "c77d19e84ea83d9e",
    "mods.smart_ai.valuation:expected_price": "f76cc4c6d69ac6fc",
    "mods.smart_ai.valuation:rounds_left": "609fe0f26b8190b0",
    "mods.smart_ai.valuation:carried_over": "1dba99777cfb0d50",
    "mods.smart_ai.market:forecast_price": "cc588f80c634bdd5",
    "mods.smart_ai.market:_supply_demand": "d8e3246715fe6872",
    "mule_game.world.production:clamp_output": "c1aa92e67e70d06d",
    "mods.smart_ai.goods_auction:seller_step": "9fb771b9a659d3f3",
    "mods.smart_ai.goods_auction:buyer_step": "4ff3a96c7d6cc24e",
    "mods.smart_ai.goods_auction:shortfall": "dbebc25e80b0c02b",
    "mods.smart_ai.goods_auction:BidWatch.observe": "23fab3829237f0e2",
    "mods.smart_ai.goods_auction:BidWatch.holds": "3b30f96d340ae80b",
    "mods.smart_ai.goods_auction:GoodsTrader._lean": "1e5ce5cd4d52e527",
    "mods.smart_ai.motion:mix32": "93c17fbc6b9d7864",
    "mods.smart_ai.motion:hash_of": "72a435695fac9a7f",
    "mods.smart_ai.motion:unit": "bdcd023730f4ed84",
    "mods.smart_ai.motion:Walker.step": "44b4397205c95f44",
    "mods.smart_ai.motion:Walker._stagger": "45dae0ded729c271",
    "mods.smart_ai.motion:Walker._trade_in_reach": "2f1d163a3bc0cbd2",
    "mods.smart_ai.motion:Walker._level_neighbour_moves": "84e425c16aa61d32",
    "mods.smart_ai.motion:Walker.lean": "735d285fcf164ad1",
    "mods.smart_ai.motion:Walker.ticks_left": "20efa1b9dbbd027e",
    "mods.ai_personalities.strategies.strategy:GenomeStrategy._lean": "0f5377ecc3775366",
    "mule_game.sim.fast_ai:_holdings": "25f098a9b692c12b",
    "mule_game.sim.fast_ai:_forecast": "dedc618e3182f80e",
    "mule_game.sim.fast_ai:forecast_values": "515a40096ad9756d",
    "mule_game.sim.fast_ai:_points": "287e7f5a42f3ffbe",
    "mule_game.sim.fast_ai:_worth": "d59995d5e796ae9a",
    "mule_game.sim.fast_ai:_best_good": "614df3ad61007305",
    "mule_game.sim.fast_ai:score_land": "2ea479e4ac7bddbe",
    "mule_game.sim.fast_ai:best_mule_move": "eedbe2a40b2756db",
    "mule_game.sim.fast_ai:_map": "92299395029c84f5",
    "mule_game.world.ai:forecast_values": "753ed85fb4d9e6e8",
    "mule_game.world.ai:_simulated_prices": "c359b2cc8c3ac6f2",
    "mule_game.world.ai:plot_good_value": "968fed748d31dd42",
    "mule_game.world.ai:best_good_for_plot": "7ecd2dae0645d00d",
    "mule_game.world.ai:score_land": "9b866400496663c5",
    "mule_game.world.ai:best_mule_move": "6b9cc16e5bea64d9",
    "mule_game.world.store:smithore_supply": "544e44f933440bc1",
    "mule_game.world.store:update_food_price": "91339bf25b8ca6eb",
    "mule_game.world.store:update_energy_price": "6b95f363bc29bb93",
    "mule_game.world.store:update_smithore_and_crystite_price": "f256c658a0490a03",
    "mule_game.world.store:food_demand": "1a92bdcf9bbbb28c",
    "mule_game.world.store:food_supply": "8d8be71566eba00f",
    "mule_game.world.store:energy_supply_and_demand": "4b53f6db426848bb",
    "mule_game.world.store:supply_and_demand_price": "8c1877504aad536a",
    "mule_game.world.production:produce": "443c5342fbffc51c",
    "mule_game.world.model:Colony.holdings": "534f5ccbaeaf653a",
    "mule_game.world.production:plot_output": "a3da2f50f0320661",
    "mule_game.world.production:switch_off_mules": "842730e148cd4c2f",
    "mule_game.world.production:run_production": "b44b482953f2c0b8",
    "mule_game.sim.game:reveal_draws": "2f08347406c02952",
    "mule_game.sim.game:c_production": "f787e7cb3a378bba",
    "mule_game.world.rng:Random.spread": "52b93b83e2893ddf",
    "mule_game.world.rng:Random.below": "f4ef6024dcbdb757",
    "mule_game.world.rng:Random.next_byte": "9a144d91f7c4266f",
    "mule_game.world.planet:spread_crystite": "3620dc2444fc9376",
    "mule_game.world.planet:crystite_diamonds": "c7fd7b94d958a5b0",
    "mule_game.world.model:Plot.output_per_mule": "c0e07122553600d4",
    "mods.smart_ai.market:PriceCurve.__call__": "07a18df67f8bbe65",
}
_P = "mods.ai_personalities.strategies."
_S = "mods.smart_ai"
# the groups the C code takes over only whole
_WALK = tuple(k for k in MIRRORED if k.startswith(_S + ".motion:")) + tuple(
    _S + ".goods_auction:" + k for k in ("seller_step", "buyer_step", "shortfall", "BidWatch.observe",
                                         "BidWatch.holds"))

GROUPS = {
    "genome_goods": (_P + "strategy:GenomeStrategy.goods_move", _P + "strategy:GenomeStrategy._sell",
                     _P + "strategy:GenomeStrategy._buy", _P + "strategy:price_at",
                     _P + "helper:HelperStrategy._sell", _P + "strategy:GenomeStrategy._lean")
    + _WALK,
    "genome_land": (_P + "strategy:GenomeStrategy.land_auction_move", _P + "strategy:GenomeStrategy._rival_limit"),
    "cunning_goods": (_S + ":SmartComputer.goods_move", _S + ".goods_auction:GoodsTrader.move",
                      _S + ".goods_auction:GoodsTrader._sell", _S + ".goods_auction:GoodsTrader._buy",
                      _S + ".goods_auction:GoodsTrader._first_squeezer",
                      _S + ".goods_auction:ShortageSqueeze.target", _S + ".goods_auction:price_at",
                      _S + ".goods_auction:GoodsTrader._lean") + _WALK,
    "cunning_land": (_S + ":SmartComputer.land_auction_move", _S + ".land_auction:LandBluff.move",
                     _S + ".land_auction:LandBluff._lead", _S + ".land_auction:LandBluff._drop"),
    "genome_value": tuple(k for k in MIRRORED if k.startswith(_P + "valuation:"))
    + ("mule_game.world.store:supply_and_demand_price", "mule_game.world.store:capped_price",
       _S + ".crystite:expected_level"),
    "smart_value": tuple(k for k in MIRRORED if k.startswith(_S + ".valuation:"))
    + (_S + ".market:forecast_price", _S + ".market:_supply_demand", "mule_game.world.production:clamp_output",
       "mule_game.world.store:supply_and_demand_price", "mule_game.world.store:capped_price",
       _S + ".crystite:expected_level"),
    "original_ai": tuple(k for k in MIRRORED if k.startswith(("mule_game.sim.fast_ai:", "mule_game.world.ai:")))
    + tuple("mule_game.world.store:" + k for k in ("smithore_supply", "update_food_price", "update_energy_price",
                                                  "update_smithore_and_crystite_price", "food_demand",
                                                  "food_supply", "energy_supply_and_demand", "supply_and_demand_price"))
    + ("mule_game.world.production:produce", "mule_game.world.model:Colony.holdings"),
    "production": tuple("mule_game.world.production:" + k for k in (
        "produce", "plot_output", "clamp_output", "switch_off_mules", "run_production"))
    + ("mule_game.sim.game:reveal_draws", "mule_game.sim.game:c_production", "mule_game.world.rng:Random.spread",
       "mule_game.world.rng:Random.below", "mule_game.world.rng:Random.next_byte",
       "mule_game.world.planet:spread_crystite", "mule_game.world.planet:crystite_diamonds",
       "mule_game.world.model:Plot.output_per_mule", "mule_game.world.model:Colony.holdings"),
    "planner": (_S + ".planner:Farm.per_round", _S + ".planner:Farm.cost", _S + ".planner:Farm.value",
                _S + ".planner:Farm.climb", _S + ".planner:Farm.plan", _S + ".market:PriceCurve.__call__"),
}

_checked: dict = {}
_said: set = set()


def fingerprint(key: str) -> str | None:
    mod_name, qual = key.split(":")
    mod = sys.modules.get(mod_name)
    if mod is None:
        try:
            mod = importlib.import_module(mod_name)
        except ImportError:
            return None
    obj = mod
    for part in qual.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return None
    if mod_name == "mule_game.world.ai" and getattr(obj, "__module__", mod_name) != mod_name:
        # (sim.fast_ai.installed() puts its functions in place of world/ai.py's
        # for a game: the core's own are kept in fast_ai._core)
        fast = sys.modules.get("mule_game.sim.fast_ai")
        obj = fast._core.get(qual, obj) if fast is not None else obj
    try:
        src = inspect.getsource(obj)
    except (OSError, TypeError):
        return None
    text = "\n".join(line.rstrip() for line in src.splitlines())
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def unchanged(group: str) -> bool:
    """Whether every function of the group is still the source C mirrors
    (worked out once a process)."""
    found = _checked.get(group)
    if found is None:
        changed = [k for k in GROUPS[group] if fingerprint(k) != MIRRORED[k]]
        found = _checked[group] = not changed
        if changed and group not in _said:
            _said.add(group)
            print(f"note: the C engine leaves {group} to Python - changed since mirrored in C: "
                  f"{', '.join(changed)} (see mule_game/sim/c_engine/mirrors.py)", file=sys.stderr)
    return found


if __name__ == "__main__":
    sys.path.insert(0, ".")
    for k in MIRRORED:
        print(f'    "{k}": "{fingerprint(k)}",')
