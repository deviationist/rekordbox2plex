import random

import pytest

from rekordbox2plex.utils.reorder import plan_moves


def apply(current, moves):
    result = list(current)
    for id, after in moves:
        result.remove(id)
        result.insert(result.index(after) + 1 if after is not None else 0, id)
    return result


@pytest.mark.parametrize(
    "current, wanted, moves",
    [
        ([], [], 0),
        ([1, 2, 3], [1, 2, 3], 0),
        ([2, 3, 4, 1], [1, 2, 3, 4], 1),  # added at the end, belongs at the top
        ([1, 2, 3, 4], [2, 3, 4, 1], 1),
        ([3, 2, 1], [1, 2, 3], 2),
        ([1, 9, 2], [1, 2], 0),  # 9 isn't ours to move
    ],
)
def test_the_fewest_moves(current, wanted, moves):
    assert len(plan_moves(current, wanted)) == moves


def test_moves_give_the_wanted_order():
    pick = random.Random(1)
    for _ in range(300):
        current = pick.sample(range(30), pick.randint(0, 12))
        wanted = pick.sample(current, pick.randint(0, len(current)))
        moved = apply(current, plan_moves(current, wanted))
        assert [i for i in moved if i in wanted] == wanted
        assert sorted(moved) == sorted(current)
