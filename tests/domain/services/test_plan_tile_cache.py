import unittest

from ost_visualizer.domain.services.plan_tile_cache import PlanTileCache

TILE = 100


class PlanTileCacheTests(unittest.TestCase):
    def test_least_recently_used_tiles_are_evicted_first(self):
        cache = PlanTileCache(3 * TILE)
        for key in ("a", "b", "c"):
            self.assertEqual(cache.put(key, TILE), [])
        cache.touch(["a"])
        self.assertEqual(cache.put("d", TILE), ["b"])
        self.assertEqual(cache.keys(), ["c", "a", "d"])
        self.assertEqual(cache.used_bytes, 3 * TILE)

    def test_protected_tiles_are_never_evicted(self):
        cache = PlanTileCache(2 * TILE)
        cache.put("a", TILE)
        cache.put("b", TILE)
        self.assertEqual(cache.put("c", TILE, protected={"a"}), ["b"])
        self.assertIn("a", cache)

    def test_a_tile_that_cannot_fit_is_rejected_and_the_budget_holds(self):
        cache = PlanTileCache(2 * TILE)
        cache.put("a", TILE)
        cache.put("b", TILE)
        self.assertEqual(cache.put("c", TILE, protected={"a", "b"}), ["c"])
        self.assertNotIn("c", cache)
        self.assertEqual(cache.put("huge", 3 * TILE), ["huge"])
        self.assertLessEqual(cache.used_bytes, cache.budget_bytes)

    def test_putting_an_existing_tile_refreshes_it_without_double_counting(self):
        cache = PlanTileCache(2 * TILE)
        cache.put("a", TILE)
        cache.put("b", TILE)
        self.assertEqual(cache.put("a", TILE), [])
        self.assertEqual(cache.keys(), ["b", "a"])
        self.assertEqual(cache.used_bytes, 2 * TILE)

    def test_a_smaller_budget_evicts_down_to_it(self):
        cache = PlanTileCache(4 * TILE)
        for key in ("a", "b", "c", "d"):
            cache.put(key, TILE)
        self.assertEqual(cache.set_budget(2 * TILE, protected={"a"}), ["b", "c"])
        self.assertEqual(cache.keys(), ["a", "d"])

    def test_a_negative_budget_is_zero_and_keeps_only_empty_or_protected_tiles(self):
        cache = PlanTileCache(-5)
        self.assertEqual(cache.budget_bytes, 0)
        self.assertEqual(cache.put("a", 1), ["a"])
        self.assertEqual(cache.put("empty", -3), [])
        self.assertEqual((cache.keys(), cache.used_bytes), (["empty"], 0))
        cache = PlanTileCache(2 * TILE)
        cache.put("a", TILE)
        cache.put("b", TILE)
        self.assertEqual(cache.set_budget(-1, protected={"a"}), ["b"])
        self.assertEqual((cache.budget_bytes, cache.used_bytes), (0, TILE))

    def test_keys_that_are_not_loaded_change_nothing(self):
        cache = PlanTileCache(2 * TILE)
        cache.put("a", TILE)
        cache.put("b", TILE)
        cache.touch(["gone", "a"])
        self.assertEqual(cache.keys(), ["b", "a"])
        self.assertEqual(cache.put("c", TILE, protected={"gone"}), ["b"])
        self.assertEqual(cache.keys(), ["a", "c"])

    def test_remove_and_clear_return_what_left(self):
        cache = PlanTileCache(4 * TILE)
        cache.put("a", TILE)
        cache.put("b", TILE)
        self.assertTrue(cache.remove("a"))
        self.assertFalse(cache.remove("a"))
        self.assertEqual(cache.clear(), ["b"])
        self.assertEqual(cache.used_bytes, 0)
        self.assertEqual(len(cache), 0)


if __name__ == "__main__":
    unittest.main()
