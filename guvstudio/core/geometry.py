"""Coordinate scale, channel reference schema and stable object labels."""

SIDE = 976

REFERENCE_DIAMETER = 4.418426007
REFERENCE_HEADERS = ("Name", "Time", "Scene", "Area", "At647", "EGFP", "Diameter", "Group")


def native_center(o, native):
    return (o["x"] + 0.5) * native / SIDE - 0.5, (o["y"] + 0.5) * native / SIDE - 0.5


def fixed_guv_id(scene_key, index):
    return f"{scene_key}_G{index:02}"


def track_guv_id(plan, index):
    number = plan["cohort_numbers"][index] if "cohort_numbers" in plan else index + 1
    return fixed_guv_id(plan["key"], number)
