import random


class NonCryptographicRandom(random.Random):
    """Reproducible test data, sampling and polling jitter; never secrets."""
