"""Project-defined response statistics and ranked regions, not attack rules."""
import numpy as np
from scipy import ndimage

VERSION = 'spatial-candidates-v1'
CONFIG = {'version': VERSION, 'point_percentile': 99, 'window_percentile': 95,
          'window': 15, 'stride': 10,
          'selection': 'positive response >= percentile; ties retained',
          'ranking': 'peak descending, mean descending, area descending, y/x ascending',
          'coordinates': 'EXIF-oriented image; xyxy, zero based, right/bottom exclusive'}


def ranked_regions(mask, response, *, offset=(0, 0), image_shape=None, padding=0):
    """Keep every 8-connected component; ranking never removes candidates."""
    mask = np.asarray(mask, dtype=bool)
    response = np.asarray(response, dtype=float)
    if mask.shape != response.shape or mask.ndim != 2 or not np.isfinite(response).all():
        raise ValueError('Expected matching finite 2D response and mask')
    labels, count = ndimage.label(mask, structure=np.ones((3, 3)))
    objects = ndimage.find_objects(labels)
    areas = np.bincount(labels.ravel(), minlength=count + 1)
    ids = np.arange(1, count + 1)
    peaks = ndimage.maximum(response, labels, ids) if count else []
    means = ndimage.mean(response, labels, ids) if count else []
    oy, ox = offset
    height, width = image_shape or mask.shape
    regions = []
    for i, bounds in enumerate(objects):
        if bounds is None:
            continue
        y, x = bounds
        regions.append({'box_xyxy': [max(0, x.start + ox - padding), max(0, y.start + oy - padding),
                         min(width, x.stop + ox + padding), min(height, y.stop + oy + padding)],
                        'pixel_count': int(areas[i+1]), 'peak_response': float(peaks[i]),
                        'mean_response': float(means[i])})
    regions.sort(key=lambda r: (-r['peak_response'], -r['mean_response'], -r['pixel_count'],
                               r['box_xyxy'][1], r['box_xyxy'][0]))
    for rank, region in enumerate(regions, 1):
        region['rank'] = rank
    return regions


def local_response(response):
    """Compute on valid samples only; zero maps produce no selected pixels."""
    response = np.asarray(response, dtype=float)
    if response.ndim != 2 or not response.size or not np.isfinite(response).all() or (response < 0).any():
        raise ValueError('Expected a nonempty finite nonnegative response map')
    h, w = response.shape
    wh, ww = min(CONFIG['window'], h), min(CONFIG['window'], w)
    def starts(n, size):
        result = list(range(0, n-size+1, CONFIG['stride']))
        if result[-1] != n-size:
            result.append(n-size)
        return np.array(result)
    yy, xx = np.meshgrid(starts(h, wh), starts(w, ww), indexing='ij')
    integral = np.pad(response.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    means = (integral[yy+wh, xx+ww] - integral[yy, xx+ww] - integral[yy+wh, xx] + integral[yy, xx]) / (wh*ww)
    threshold = float(np.percentile(response, CONFIG['point_percentile']))
    wt = float(np.percentile(means, CONFIG['window_percentile']))
    mask = (response > 0) & (response >= threshold)
    selected = (means > 0) & (means >= wt)
    values = {'response_p95': float(np.percentile(response, 95)),
              'response_p99': threshold, 'response_p999': float(np.percentile(response, 99.9)),
              'response_max': float(response.max()), 'strong_point_ratio': float(mask.mean()),
              'window_mean_p95': wt, 'window_mean_max': float(means.max()),
              'strong_window_ratio': float(selected.mean())}
    return values, {'strong_mask': mask, 'window_y': yy, 'window_x': xx,
                    'window_means': means, 'selected_windows': selected,
                    'window_height': np.array(wh), 'window_width': np.array(ww)}
