"""Lot genealogy: linking input lots to the output lots made from them."""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Set, Tuple

from .model import Dataset


class Genealogy:
    """Directed links from each input lot to the output lots of the same
    transformation event, built from transformation.csv."""

    def __init__(self, ds: Dataset):
        inputs: Dict[str, Set[str]] = defaultdict(set)
        outputs: Dict[str, Set[str]] = defaultdict(set)
        for ev in ds.events:
            if not ev.event_id or not ev.tlc:
                continue
            if ev.cte == "Transformation input":
                inputs[ev.event_id].add(ev.tlc)
            elif ev.cte == "Transformation output":
                outputs[ev.event_id].add(ev.tlc)
        self.forward: Dict[str, Set[str]] = defaultdict(set)
        self.backward: Dict[str, Set[str]] = defaultdict(set)
        for event_id in set(inputs) | set(outputs):
            for i in inputs.get(event_id, ()):
                for o in outputs.get(event_id, ()):
                    if i != o:
                        self.forward[i].add(o)
                        self.backward[o].add(i)

    @staticmethod
    def _walk(start: str, links: Dict[str, Set[str]]) -> List[Tuple[int, str]]:
        """Breadth-first walk returning (steps away, lot) pairs, excluding start.
        Loops (for example from rework) are followed only once."""
        seen = {start}
        order: List[Tuple[int, str]] = []
        frontier = [start]
        depth = 0
        while frontier:
            depth += 1
            nxt = []
            for lot in frontier:
                for linked in sorted(links.get(lot, ())):
                    if linked not in seen:
                        seen.add(linked)
                        order.append((depth, linked))
                        nxt.append(linked)
            frontier = nxt
        return order

    def trace_back(self, tlc: str) -> List[Tuple[int, str]]:
        """Lots that went into ``tlc``, nearest first."""
        return self._walk(tlc, self.backward)

    def trace_forward(self, tlc: str) -> List[Tuple[int, str]]:
        """Lots made from ``tlc``, nearest first."""
        return self._walk(tlc, self.forward)

    def related(self, tlc: str) -> Set[str]:
        """``tlc`` plus every lot linked to it backward or forward."""
        lots = {tlc}
        lots.update(lot for _, lot in self.trace_back(tlc))
        lots.update(lot for _, lot in self.trace_forward(tlc))
        return lots
