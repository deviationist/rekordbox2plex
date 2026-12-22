"""Work out how to put a list in order with as few moves as possible."""

from bisect import bisect_left
from typing import List, Optional, Sequence, Tuple


def plan_moves(
    current: Sequence[int], wanted: Sequence[int]
) -> List[Tuple[int, Optional[int]]]:
    """Moves that put the ids in ``current`` in ``wanted``'s order.

    Each move is ``(id, id to place it after)``, with None for the very top, to be
    applied in order. ``wanted`` holds distinct ids, all in ``current``; ids only in
    ``current`` are never moved. The longest run already in order stays put, so
    adding one track at the top of a long playlist is one move."""
    position = {id: i for i, id in enumerate(current)}

    # Longest increasing subsequence of the wanted ids' current positions.
    tails: List[int] = []  # positions
    ends: List[int] = []  # index into ``wanted`` of the run ending at each tail
    previous: List[int] = []
    for i, id in enumerate(wanted):
        at = bisect_left(tails, position[id])
        previous.append(ends[at - 1] if at else -1)
        tails[at : at + 1] = [position[id]]
        ends[at : at + 1] = [i]
    stay = set()
    i = ends[-1] if ends else -1
    while i >= 0:
        stay.add(i)
        i = previous[i]

    return [
        (id, wanted[i - 1] if i else None)
        for i, id in enumerate(wanted)
        if i not in stay
    ]
