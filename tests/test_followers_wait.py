"""`mates followers --wait`: one wait in the place of asking turn after turn."""
# ruff: noqa: F811  (the fixtures are imported; tests take them as arguments by name)
import types

import pytest

import cli  # noqa: F401  (cli first: panes and cli import each other)
import followerlog
import ownwork
import panes
import usage
from cli_harness import _env, m  # noqa: F401  (fixtures)


@pytest.fixture
def world(monkeypatch):
    """A clock that only sleeping moves, and the slots free at each look (the last one stays)."""
    class World:
        now, free, slept, more = 0.0, [0], [], {}
    w = World()
    w.slept = []

    def sleep(s):
        w.slept.append(s)
        w.now += s

    def slots(h, root=None):
        n = w.free.pop(0) if len(w.free) > 1 else w.free[0]
        return {"on": True, "followers": n, "max": 1, "open": {}, "used": 40.0, "day": 4,
                "allowed": 50.0, "left": 10.0, "five_hour": 5.0, "aggr": 0.3} | w.more
    monkeypatch.setattr(followerlog, "time",  # its own, as other threads use the real one
                        types.SimpleNamespace(monotonic=lambda: w.now, sleep=sleep))
    monkeypatch.setattr(panes, "follower_slots", slots)
    monkeypatch.setattr(usage, "read", lambda: {})
    return w


def test_it_returns_once_a_follower_may_start(m, world):
    world.free = [0, 0, 1]
    code, out, _ = m.run("followers", "--wait")
    assert code == 0 and "1 more may start now" in out and world.slept == [60, 60]


def test_it_ends_at_the_limit_and_says_so(m, world):
    code, out, _ = m.run("followers", "--wait", "--minutes", "2")
    assert code == 1 and world.slept == [60, 60]
    assert out.startswith("No Claude follower could start in 2 minutes.")


def test_without_it_there_is_one_look(m, world):
    world.free = [0, 1]
    code, out, _ = m.run("followers")
    assert code == 1 and world.slept == [] and "could start in" not in out


def test_work_that_may_not_go_on_does_not_wait(m, world):
    world.more = {"stop": "the pie is closed", "own": "an idea"}
    code, out, _ = m.run("followers", "--wait")
    assert code == 1 and world.slept == [] and "the pie is closed" in out


def test_each_look_asks_for_a_slot_for_the_chats_own_work(m, world, monkeypatch):
    asked = []
    monkeypatch.setattr(ownwork, "asks", lambda sid, wants=True: asked.append(wants))
    world.free, world.more = [0, 0, 1], {"own": "an idea"}
    assert m.run("followers", "--wait")[0] == 0 and asked == [True] * 3


def test_the_limit_is_a_minute_or_more(m, world):
    assert m.run("followers", "--wait", "--minutes", "0")[0] == 2
