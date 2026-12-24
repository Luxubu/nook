"""Keeps answers that can't change. Only for things named by a commit id, never by a branch."""
import threading
from collections import OrderedDict


class Cache:
    """Forgets the least recently used answers once their total size passes the limit."""

    def __init__(self, limit, size=lambda value: 1):
        self.limit, self.size = limit, size
        self.used, self.items, self.lock = 0, OrderedDict(), threading.Lock()

    def get(self, key, make):
        with self.lock:
            if key in self.items:
                self.items.move_to_end(key)
                return self.items[key]
        value = make()  # outside the lock, so a slow answer doesn't hold up the others
        cost = self.size(value)
        with self.lock:
            if key not in self.items and cost <= self.limit // 4:
                self.items[key] = value
                self.used += cost
                while self.used > self.limit:
                    self.used -= self.size(self.items.popitem(last=False)[1])
        return value
