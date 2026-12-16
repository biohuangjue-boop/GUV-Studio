"""Initial identities and sampling for fixed membership."""

import numpy as np


def distance(a, b):
    return np.hypot(a["x"] - b["x"], a["y"] - b["y"])


def sample_indices(population, count, seed):
    if population <= count:
        return list(range(population))
    return sorted(np.random.default_rng(seed).choice(population, size=count, replace=False).tolist())


def enrolled_indices(objects, options):
    """Stream new candidates into a uniform baseline sample, preserving surviving IDs."""
    base_count = next((i for i, o in enumerate(objects) if o.get("proposal_scale")), len(objects))
    count, seed = options.samples, options.sample_seed
    original = sample_indices(base_count, count, seed)
    old_numbers = {index: i + 1 for i, index in enumerate(original)}
    slots = list(original)
    # The independent stream lets the baseline subset exactly match prior releases.
    rng = np.random.default_rng(np.random.SeedSequence([seed, 115]))
    for index in range(base_count, len(objects)):
        if len(slots) < count:
            slots.append(index)
        else:
            slot = int(rng.integers(0, index + 1))
            if slot < count:
                slots[slot] = index
    selected = sorted(slots)
    numbers = dict(old_numbers)
    for i, index in enumerate((j for j in selected if j >= base_count), len(original) + 1):
        numbers[index] = i
    if options.enroll_all:
        # Keep IDs from both the baseline and the fixed-size multiscale sample.
        # Thus a user can toggle between runs and locate the same seed object.
        available = max(numbers.values(), default=0) + 1
        for index in range(len(objects)):
            if index not in numbers:
                numbers[index] = available
                available += 1
        selected = list(range(len(objects)))
    return selected, [numbers[i] for i in selected], old_numbers
