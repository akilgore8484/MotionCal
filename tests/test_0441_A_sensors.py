"""0.44.1 helper A: MotionCal's accelerometer clients (motioncal/sensors.py).

Every started client is tracked at once, so end_clients finishes it whatever
happens next; when a later chip fails to start, the clients already started
are finished, each exactly once.

This file may be distributed under the terms of the GNU GPLv3 license."""
import collections
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from motioncal import sensors                        # noqa: E402


class Client:
    def __init__(self, msgs):
        self.msgs, self.is_finished = msgs, False


class Counting(Client):
    """Counts how often MotionCal finishes it."""
    def __init__(self, msgs):
        super().__init__(msgs)
        self.finished = 0

    def __setattr__(self, k, v):
        if k == "is_finished" and v:
            self.__dict__["finished"] = self.__dict__.get("finished", 0) + 1
        object.__setattr__(self, k, v)


class Chip:
    def __init__(self, client=None, fail=False):
        self.client, self.fail = client, fail

    def start_internal_client(self):
        if self.fail:
            raise RuntimeError("chip not answering")
        return self.client


class Slotted:
    """A client a weak reference cannot hold."""
    __slots__ = ("msgs", "is_finished")

    def __init__(self):
        self.msgs, self.is_finished = [], False


class Unhashable(Client):
    __hash__ = None


class Clients(unittest.TestCase):
    def tearDown(self):
        sensors.end_clients()

    def test_clients_of_any_kind_are_finished_by_end_clients(self):
        cs = [Client([]), Client(collections.deque([1])), Client(None), Slotted(),
              Unhashable([])]
        for c in cs:
            sensors.start_client(Chip(c))
        sensors.end_clients()
        self.assertTrue(all(c.is_finished for c in cs))
        self.assertEqual(len(cs[1].msgs), 0)            # let go of, too

    def test_a_later_chip_that_fails_finishes_the_earlier_ones_once(self):
        a, b = Counting([]), Counting([])
        with self.assertRaises(RuntimeError):
            sensors.start_clients([("a", Chip(a)), ("b", Chip(b)), ("c", Chip(fail=True))])
        self.assertEqual((a.finished, b.finished), (1, 1))
        sensors.end_clients()                           # not a second time
        self.assertEqual((a.finished, b.finished), (1, 1))

    def test_start_clients_on_success_and_end(self):
        a, b = Counting([]), Counting([])
        got = sensors.start_clients([("a", Chip(a)), ("b", Chip(b))])
        self.assertEqual([(n, c) for n, c in got], [("a", a), ("b", b)])
        self.assertIsInstance(a.msgs, sensors.PackedBatches)
        self.assertEqual((a.finished, b.finished), (0, 0))
        sensors.end_clients()
        sensors.end_clients()
        self.assertEqual((a.finished, b.finished), (1, 1))

    def test_a_client_whose_repacking_fails_is_still_tracked(self):
        class Odd(Client):
            def __setattr__(self, k, v):
                if k == "msgs" and isinstance(v, sensors.PackedBatches):
                    raise AttributeError("read-only")
                object.__setattr__(self, k, v)
        c = Odd([])
        sensors.start_client(Chip(c))
        sensors.end_clients()
        self.assertTrue(c.is_finished)

    def test_the_call_sites_start_several_chips_together(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "klippy_extras",
                                "motioncal.py")).read()
        self.assertNotIn("[(n, sensors.start_client(o)) for n, o in chips]", src)
        self.assertGreaterEqual(src.count("sensors.start_clients(chips)"), 6)


if __name__ == "__main__":
    unittest.main()
