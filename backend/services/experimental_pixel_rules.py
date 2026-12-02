"""Native-image measurements for the registered experimental pixel rules."""
from functools import cached_property

import numpy as np
from scipy import ndimage
from scipy.fft import dctn

from .frequency_features import CONFIG as FFT_CONFIG, _distribution, _radius
from .residual_features import compute_residual


RGB_BOUNDARY_METRICS = {
    'weakest_side_response': 'min_weakest_side_response',
    'mean_channel_range': 'min_mean_channel_range',
    'weakest_side_to_neighbor_ratio': 'min_weakest_side_to_neighbor_ratio',
}


def window_means(values, size, stride):
    windows = np.lib.stride_tricks.sliding_window_view(values, (size, size))
    return windows[::stride, ::stride].mean(axis=(-2, -1))


class ExperimentalImageFeatures:
    def __init__(self, image):
        self.image = image
        self._windows = {}

    @cached_property
    def rgb(self):
        return np.asarray(self.image, dtype=np.uint8)

    @cached_property
    def gray(self):
        return np.asarray(self.image.convert('L'), dtype=np.int16)

    @cached_property
    def kb(self):
        return np.abs(compute_residual(self.gray, 'kb'))

    @cached_property
    def kv(self):
        return np.abs(compute_residual(self.gray, 'kv'))

    def residual_windows(self, size, stride):
        key = (size, stride)
        if key not in self._windows:
            # Match the center coordinates on the KV valid footprint.
            kb = window_means(self.kb[1:-1, 1:-1], size, stride)
            kv = window_means(self.kv, size, stride)
            self._windows[key] = (kb, kv / (kb + 1))
        return self._windows[key]


def global_residual_measurements(features, config):
    size = config['rgb_kb_tile']
    outer = config['exclude_outer_px']
    if min(features.image.size) - 2 * outer < size:
        return None
    p10, p50 = [], []
    for index in range(3):
        residual = np.abs(compute_residual(features.rgb[:, :, index], 'kb'))
        # KB drops one pixel along every original edge.
        inset = max(0, outer - 1)
        interior = residual[inset:-inset, inset:-inset] if inset else residual
        if min(interior.shape) < size:
            return None
        tiles = window_means(interior, size, size)
        lower, median = np.percentile(tiles, [10, 50])
        p10.append(float(lower))
        p50.append(float(median))
    channel = int(np.argmax(p10))
    return {
        'channel': ('R', 'G', 'B')[channel], 'p10': p10[channel], 'p50': p50[channel],
        'gray_ratio': float(features.kv.mean() / (features.kb.mean() + 1)),
        'spread': p10[channel] / (p50[channel] + 1),
    }


def low_frequency_measurements(rgb, config):
    height, width = rgb.shape[:2]
    red = rgb[:, :, 0]
    power = (np.abs(np.fft.fft2(red, norm='ortho')) ** 2)[:, :, None]
    ac, total = _distribution(power)
    high = _radius(height, width) >= FFT_CONFIG['band_edges'][-2]
    fft_ratio = float(ac[:, :, 0][high].sum() / total[0]) if total[0] else None
    band = config['dct_band']
    rows, cols = np.ogrid[:height, :width]
    axis_radius = np.maximum(rows / height, cols / width)
    selected = (axis_radius >= band['min_inclusive']) & (axis_radius < band['max_exclusive'])
    if not selected.any():
        return fft_ratio, None
    channels = {'R': 0, 'G': 1, 'B': 2}
    sum_squares = 0.0
    for pair in config['chroma_channels']:
        left, right = (channels[name] for name in pair.split('-'))
        difference = rgb[:, :, left].astype(np.float64) - rgb[:, :, right]
        values = dctn(difference, type=2, norm='ortho')[selected]
        sum_squares += float(np.dot(values, values))
    return fft_ratio, float(np.sqrt(sum_squares / (selected.sum() * len(config['chroma_channels']))))


def component_boxes(matching, image_size, size, stride, padding, *, extra_boxes=()):
    """Union the padded, half-open windows on the original pixel grid."""
    rows, cols = np.where(matching)
    if not len(rows) and not extra_boxes:
        return []
    width, height = image_size
    xs, ys = cols * stride + 2, rows * stride + 2
    boxes = np.column_stack((xs, ys, xs + size, ys + size))
    if extra_boxes:
        boxes = np.concatenate((boxes, np.asarray(extra_boxes)), axis=0)
    left, top, right, bottom = boxes.T
    x1, y1 = np.maximum(0, left - padding), np.maximum(0, top - padding)
    x2, y2 = np.minimum(width, right + padding), np.minimum(height, bottom + padding)
    delta = np.zeros((height + 1, width + 1), dtype=np.int32)
    np.add.at(delta, (y1, x1), 1)
    np.add.at(delta, (y2, x2), 1)
    np.add.at(delta, (y2, x1), -1)
    np.add.at(delta, (y1, x2), -1)
    np.cumsum(delta, axis=0, dtype=np.int32, out=delta)
    np.cumsum(delta, axis=1, dtype=np.int32, out=delta)
    labels, _ = ndimage.label(delta[:height, :width] > 0, structure=np.ones((3, 3)))
    return [[x.start, y.start, x.stop, y.stop] for y, x in ndimage.find_objects(labels)]


def patch_boundary_results(data, config):
    thresholds = {name: config[profile_key] for name, profile_key in RGB_BOUNDARY_METRICS.items()}
    candidates = [] if data is None else data['candidates']
    results = []
    for candidate in candidates:
        measurements = {name: candidate[name] for name in thresholds}
        matched = all(measurements[name] >= threshold for name, threshold in thresholds.items())
        results.append({'box': candidate['box'], **measurements, 'matched': matched})
    boxes = [item['box'] for item in results if item['matched']]
    complete = data is not None and data['complete']
    return boxes, complete, {
        'RGB 边界已完成测量': complete, 'RGB 候选数': len(results), 'RGB 命中候选数': len(boxes),
        'RGB 边界阈值': thresholds, 'RGB 候选实测值（最多 128 项）': results[:128],
    }


def sparse_mask(rgb, rule):
    height, width = rgb.shape[:2]
    footprint = np.ones((3, 3), dtype=bool)
    footprint[1, 1] = False
    mask = np.zeros((height, width), dtype=bool)
    for index in range(rgb.shape[2]):
        channel = rgb[:, :, index].astype(np.int16)
        if rule['method'] == 'median':
            delta = np.abs(channel - ndimage.median_filter(channel, size=3))
        elif rule['method'] == 'outside_neighbor_range':
            lower = ndimage.minimum_filter(channel, footprint=footprint)
            upper = ndimage.maximum_filter(channel, footprint=footprint)
            delta = np.maximum(lower - channel, channel - upper)
        else:
            raise ValueError(f"Unsupported sparse pixel measurement: {rule['method']}")
        mask |= delta >= rule['threshold']
    mask[[0, -1], :] = False
    mask[:, [0, -1]] = False
    return mask
