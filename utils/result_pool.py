from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TypeVar


T = TypeVar("T")


def round_robin_unique(
    buckets: Iterable[list[T]], limit: int, key: Callable[[T], str]
) -> list[T]:
    """Take unique items fairly across query/page result buckets."""
    queues = [bucket for bucket in buckets if bucket]
    positions = [0] * len(queues)
    seen: set[str] = set()
    selected: list[T] = []

    while len(selected) < limit:
        progressed = False
        for index, bucket in enumerate(queues):
            while positions[index] < len(bucket):
                item = bucket[positions[index]]
                positions[index] += 1
                item_key = key(item)
                if not item_key or item_key in seen:
                    continue
                seen.add(item_key)
                selected.append(item)
                progressed = True
                break
            if len(selected) >= limit:
                break
        if not progressed:
            break
    return selected
