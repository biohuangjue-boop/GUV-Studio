"""One reader cache per thread. Source metadata and channel selection."""

from contextlib import contextmanager
from threading import local

from guvstudio.imaging.czi import CziError
from guvstudio.imaging.media import load_dataset

_readers = local()


def dataset(path, files=()):
    # A video reader owns a seek cursor. Keep a separate cached reader on each
    # analysis thread when the interactive preview reads multiple frames.
    if not hasattr(_readers, "load"):
        from guvstudio.imaging.media import ReaderCache

        _readers.load = ReaderCache(load_dataset)
    return _readers.load(path, files)


@contextmanager
def isolated_readers():
    """Release TIFF and video handles after a standalone inspection in a persistent process."""
    from guvstudio.imaging.media import ReaderCache

    previous = getattr(_readers, "load", None)
    cache = _readers.load = ReaderCache(load_dataset)
    try:
        yield
    finally:
        if previous is None:
            del _readers.load
        else:
            _readers.load = previous
        for data, _ in cache.items.values():
            if getattr(data, "reader", None) is not None:
                data.reader.close()
            if getattr(data, "capture", None) is not None:
                data.capture.release()
        cache.cache_clear()


def source_data(source):
    return dataset(source.path, tuple(source.files or ()))


def spatial_scale(source):
    return source.pixel_um or 1.0


def spatial_unit(source):
    return "µm" if source.pixel_um else "px"


def signal_unit(data, source=None):
    unit = getattr(data, "signal_unit", "ADU")
    bf = getattr(source, "brightfield", None)
    return f"明场灰度（{unit}）" if bf is not None and source.egfp == bf else unit


def tracking_channel(source):
    override = getattr(source, "locator_override", None)
    if override is not None:
        return override
    if source.locator_channel is not None:
        return source.locator_channel
    from guvstudio.imaging.brightfield import preferred_locator

    return preferred_locator(source)


def quant_channels(data, source):
    chosen = data.channels if source.channels is None else source.channels
    if any(c not in data.channels for c in chosen):
        raise CziError(f"{data.path.name} 的定量通道选择无效")
    bf = getattr(source, "brightfield", None)
    if bf is not None:
        if type(bf) is not int or bf not in data.channels or bf == source.membrane:
            raise CziError("请选择存在的明场通道，且不能与膜通道相同")
        if bf == source.egfp and len(data.channels) > 1:
            raise CziError("请在通道与标定中选择明场以外的主定量通道")
        chosen = [c for c in chosen if c != bf]
    return list(dict.fromkeys((source.egfp, *chosen)))
