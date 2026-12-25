"""Who plays each seat of a simulated game: turns entrant specs into the
core's computer-strategy hook (``modding.ComputerStrategy``)."""
from __future__ import annotations

import os

from .. import modding


def label(spec) -> str:
    if spec is None:
        return "original"
    if isinstance(spec, dict):
        return spec.get("label", "genome")
    if isinstance(spec, str):
        return spec
    return getattr(spec, "name", None) or type(spec).__name__


def personality_genes(spec: str) -> tuple[dict, str]:
    """The genes (and name) of ``p:<id>`` (a personality) or ``g:<path>`` (a genome file)."""
    from mods.ai_personalities.strategies import genome as G
    if spec.startswith("p:"):
        data = G.load(os.path.join(G.PERSONALITIES_DIR, spec[2:] + ".json"))
    elif spec.startswith("g:"):
        data = G.load(spec[2:])
    else:
        raise ValueError(spec)
    return data["genes"], data.get("name", spec)


def _spec_path(spec: str) -> str:
    from mods.ai_personalities.strategies import genome as G
    return os.path.join(G.PERSONALITIES_DIR, spec[2:] + ".json") if spec.startswith("p:") else spec[2:]


def _kind(spec: str) -> str | None:
    """The "strategy" of a personality file (spoiler, helper, neural, neural_full; None: the genome strategy)."""
    import json
    try:
        with open(_spec_path(spec)) as f:
            return json.load(f).get("strategy")
    except (OSError, ValueError):
        return None


def _colony_minded(spec: str) -> bool:
    """A personality file of the spoiler or the helper ("strategy" in the file)."""
    import json
    try:
        with open(_spec_path(spec)) as f:
            return json.load(f).get("strategy") in ("spoiler", "helper")
    except (OSError, ValueError):
        return False


class Seats:
    """Activates the mods for one game and installs one strategy per seat
    (``close()`` turns the mods off again)."""

    def __init__(self, specs: list, seed: int, mods=(), settings=None):
        self.objects: dict[int, object] = {}
        self.cunning_fn = None
        ids = list(mods)
        settings = {k: dict(v) for k, v in (settings or {}).items()}
        levels = {s.split(":", 1)[1] if ":" in s else "sharp"
                  for s in specs if isinstance(s, str) and s.startswith("cunning")}
        if levels:
            if "smart_ai" not in ids:
                ids.append("smart_ai")
            settings["smart_ai"] = dict(settings.get("smart_ai", {}), computers="all", level=sorted(levels)[0])
        modding.activate(ids, settings)
        mod_strategies = list(modding._active.strategies)
        if levels:
            self.cunning_fn = mod_strategies[0] if mod_strategies else None
            for fn in mod_strategies:           # the smart_ai mod's own hook
                if getattr(fn, "__module__", "").startswith("mods.smart_ai"):
                    self.cunning_fn = fn
                    break
        for p, spec in enumerate(specs):
            if spec is None or spec == "original":
                self.objects[p] = None
            elif isinstance(spec, dict) and spec.get("policy") is not None:     # a neural player
                from mods.ai_personalities.strategies.neural import NeuralStrategy
                self.objects[p] = NeuralStrategy(spec["genes"], spec["policy"], seed=seed * 4 + p,
                                                 name=label(spec), hidden=spec.get("hidden", 24),
                                                 variability=spec.get("variability", 0.0))
            elif isinstance(spec, dict):
                self.objects[p] = self._genome(spec["genes"], seed, p, label(spec), spec.get("variability", 0.0))
            elif isinstance(spec, str) and spec[:2] in ("p:", "g:") and _kind(spec) == "neural_full":
                from mods.ai_personalities.strategies import neural_full     # the fully neural player
                self.objects[p] = neural_full.strategy_from_file(_spec_path(spec), seed * 4 + p)
            elif isinstance(spec, str) and spec[:2] in ("p:", "g:") and _kind(spec) == "central":
                from mods.ai_personalities.strategies import central     # the Colony Director
                self.objects[p] = central.strategy_from_file(_spec_path(spec), seed * 4 + p)
            elif isinstance(spec, str) and spec[:2] in ("p:", "g:") and _kind(spec) == "neural":
                from mods.ai_personalities.strategies import neural
                self.objects[p] = neural.strategy_from_file(_spec_path(spec), seed * 4 + p)
            elif isinstance(spec, str) and spec[:2] in ("p:", "g:") and _colony_minded(spec):
                from mods.ai_personalities import colony_strategy     # the spoiler / helper
                self.objects[p] = colony_strategy(_spec_path(spec), seed * 4 + p)
            elif isinstance(spec, str) and spec[:2] in ("p:", "g:"):
                genes, name = personality_genes(spec)
                self.objects[p] = self._genome(genes, seed, p, name)
            elif isinstance(spec, str) and spec.startswith("cunning"):
                self.objects[p] = "cunning"
            elif isinstance(spec, modding.ComputerStrategy) or callable(spec):
                self.objects[p] = spec
            else:
                raise ValueError(f"unknown entrant {spec!r}")
        if any(o is not None for o in self.objects.values()):
            modding._active.strategies[:] = [self.strategy]

    @staticmethod
    def _genome(genes, seed, p, name, variability=0.0):
        from mods.ai_personalities.strategies.strategy import GenomeStrategy
        return GenomeStrategy(genes, seed=seed * 4 + p, name=name, variability=variability)

    def strategy(self, colony, player):
        found = self.objects.get(player.number)
        if found == "cunning":
            return self.cunning_fn(colony, player)
        if found is None or isinstance(found, modding.ComputerStrategy):
            return found
        return found(colony, player)

    def close(self) -> None:
        modding.deactivate()
