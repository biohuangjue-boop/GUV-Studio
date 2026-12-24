"""Explicit transmitted-light channel role. Never infer it from intensity or channel order."""

import re

_NAME = re.compile(
    r"(?<![a-z0-9])(?:bf|bright[ _-]*field|transmitted[ _-]*light|transmission|tl[ _-]*bright[ _-]*field)(?![a-z])"
    r"|明场|透射光",
    re.I,
)


def identify(data):
    matches = [c for c in data.channels if _NAME.search(str(data.channel_names.get(c, "")))]
    return matches[0] if len(matches) == 1 else None


def label(name):
    return str(name) if "明场" in str(name) else "明场 · " + str(name)


def primary_for(channels, primary, bf, membrane=None):
    """Do not report a structural image as fluorescence in a multichannel study."""
    if bf is None or primary != bf:
        return primary
    return next((c for c in channels if c not in (bf, membrane)), next((c for c in channels if c != bf), bf))


def preferred_locator(source):
    if source.membrane is not None:
        return source.membrane
    bf = getattr(source, "brightfield", None)
    return source.egfp if bf is None else bf


def measurement_name(data, source, channel):
    name = data.channel_names[channel]
    return label(name) if channel == getattr(source, "brightfield", None) else name
