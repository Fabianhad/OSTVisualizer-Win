import threading
import unittest

from tests.helpers.lock_guard import guard_mapping, guard_set


class LockGuardTests(unittest.TestCase):
    MAPPING_USES = (
        lambda d: d["a"],
        lambda d: d.get("a"),
        lambda d: "a" in d,
        len,
        list,
        dict,
        lambda d: list(d.items()),
        lambda d: list(d.keys()),
        lambda d: list(d.values()),
        lambda d: d.copy(),
        lambda d: d.__setitem__("b", 2),
        lambda d: d.setdefault("b", 2),
        lambda d: d.update(b=2),
        lambda d: d.pop("a"),
        lambda d: d.popitem(),
        lambda d: d.__delitem__("a"),
        lambda d: d.clear(),
    )
    SET_USES = (
        lambda s: "a" in s,
        len,
        sorted,
        lambda s: s.copy(),
        lambda s: next(iter(s)),
        lambda s: s.union({"b"}),
        lambda s: s.difference({"b"}),
        lambda s: s.intersection({"a"}),
        lambda s: s.issubset({"a"}),
        lambda s: s.add("b"),
        lambda s: s.discard("b"),
        lambda s: s.remove("a"),
        lambda s: s.pop(),
        lambda s: s.update({"b"}),
        lambda s: s.clear(),
    )

    def check(self, make, uses, plain):
        for number, use in enumerate(uses):
            with self.subTest(use=number):
                lock = threading.Lock()
                with self.assertRaisesRegex(AssertionError, "without the lock"):
                    use(make(lock, plain))
                guarded = make(lock, plain)
                with lock:
                    self.assertEqual(use(guarded), use(type(plain)(plain)))

    def test_every_use_of_a_guarded_mapping_needs_the_lock(self):
        self.check(guard_mapping, self.MAPPING_USES, {"a": 1})

    def test_every_use_of_a_guarded_set_needs_the_lock(self):
        self.check(guard_set, self.SET_USES, {"a"})

    def test_the_guard_holds_a_copy_with_the_same_content(self):
        lock = threading.Lock()
        mapping, values = {"a": 1}, {"a"}
        guarded_mapping = guard_mapping(lock, mapping)
        guarded_set = guard_set(lock, values)
        mapping["b"] = 2
        values.add("b")
        with lock:
            self.assertEqual(guarded_mapping, {"a": 1})
            self.assertEqual(guarded_set, {"a"})


if __name__ == "__main__":
    unittest.main()
