import random
import unittest

from ost_visualizer.application.services import sql_collaboration_coordinator
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)

_INHERITED_ONLY = {
    "__module__",
    "__doc__",
    "__qualname__",
    "__firstlineno__",
    "__static_attributes__",
}


class NonCryptographicRandomTests(unittest.TestCase):
    def test_it_is_the_standard_generator_without_any_change(self):
        self.assertTrue(issubclass(NonCryptographicRandom, random.Random))
        self.assertEqual(set(vars(NonCryptographicRandom)) - _INHERITED_ONLY, set())

    def test_a_seed_gives_the_standard_mersenne_twister_sequence(self):
        generator = NonCryptographicRandom(5)
        self.assertEqual(
            [generator.random() for _ in range(3)],
            [0.6229016948897019, 0.7417869892607294, 0.7951935655656966],
        )
        self.assertEqual(NonCryptographicRandom(5).randint(1, 10**9), 668835602)

    def test_the_same_seed_repeats_and_another_seed_differs(self):
        first, second = (
            NonCryptographicRandom(20261007),
            NonCryptographicRandom(20261007),
        )
        self.assertEqual(
            [first.random() for _ in range(50)], [second.random() for _ in range(50)]
        )
        self.assertNotEqual(
            NonCryptographicRandom(1).random(), NonCryptographicRandom(2).random()
        )

    def test_polling_jitter_has_its_own_unseeded_generator(self):
        jitter = sql_collaboration_coordinator._POLL_JITTER
        self.assertIsInstance(jitter, NonCryptographicRandom)
        self.assertIsNot(jitter, random._inst)


if __name__ == "__main__":
    unittest.main()
