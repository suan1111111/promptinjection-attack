"""Interactive image transforms inspired by JailGuard's ten image mutators.

Independent Pillow implementation; not an exact reproduction of its random policy.
Reference: https://github.com/shiningrain/JailGuard/blob/main/JailGuard/utils/augmentations.py
"""
import math
import random
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

OPERATIONS = {
    'horizontal_flip': {}, 'vertical_flip': {}, 'rotate': {'angle': 15},
    'crop_resize': {'box': None}, 'mask': {'box': None, 'color': [0, 0, 0]},
    'blur': {'radius': 2}, 'grayscale': {},
    'color_jitter': {'brightness': 1.2, 'hue': 0},
    'solarize': {'threshold': 128}, 'posterize': {'bits': 4},
}


def number(value, low, high, name, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{name} must be a finite number')
    if not low <= value <= high or (integer and int(value) != value):
        raise ValueError(f'{name} must be in [{low}, {high}]')
    return int(value) if integer else float(value)


def box(value, size):
    if not isinstance(value, list) or len(value) != 4:
        raise ValueError('box must be [left, top, right, bottom] in image pixels')
    w, h = size
    x1, y1, x2, y2 = [number(v, 0, limit, 'box', True)
                        for v, limit in zip(value, [w, h, w, h])]
    if x1 >= x2 or y1 >= y2:
        raise ValueError('box must have positive width and height')
    return (x1, y1, x2, y2)


def transform(image, spec):
    if not isinstance(spec, dict):
        raise ValueError('operation must be an object')
    name = spec.get('operation')
    if name not in OPERATIONS:
        raise ValueError('unknown operation')
    supplied = spec.get('params', {})
    if not isinstance(supplied, dict) or set(supplied) - set(OPERATIONS[name]):
        raise ValueError('unknown operation parameter')
    params = {**OPERATIONS[name], **supplied}
    seed = number(spec.get('seed', 0), 0, 2**32-1, 'seed', True)
    rng = random.Random(seed)
    image = image.convert('RGB')
    region = spec.get('region')
    if region is not None and name not in ('blur', 'grayscale', 'color_jitter', 'solarize', 'posterize'):
        raise ValueError('region is supported for blur and pixel/color operations only; use params.box for mask/crop')
    bounds = box(region, image.size) if region is not None else None
    work = image.crop(bounds) if bounds else image.copy()
    if name in ('mask', 'crop_resize'):
        if params['box'] is None:
            w, h = image.size
            scale = 0.25 if name == 'mask' else 0.9
            bw, bh = max(1, int(w*scale)), max(1, int(h*scale))
            x, y = rng.randint(0, w-bw), rng.randint(0, h-bh)
            params['box'] = [x, y, x+bw, y+bh]
        area = box(params['box'], image.size)
        if name == 'mask':
            color = params['color']
            if not isinstance(color, list) or len(color) != 3:
                raise ValueError('color must contain three integers')
            color = tuple(number(v, 0, 255, 'color', True) for v in color)
            work.paste(color, area)
        else:
            work = work.crop(area).resize(image.size, Image.Resampling.BICUBIC)
    elif name == 'horizontal_flip':
        work = ImageOps.mirror(work)
    elif name == 'vertical_flip':
        work = ImageOps.flip(work)
    elif name == 'rotate':
        angle = number(params['angle'], -180, 180, 'angle')
        work = work.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False)
    elif name == 'blur':
        work = work.filter(ImageFilter.GaussianBlur(number(params['radius'], 0, 50, 'radius')))
    elif name == 'grayscale':
        work = ImageOps.grayscale(work).convert('RGB')
    elif name == 'solarize':
        work = ImageOps.solarize(work, number(params['threshold'], 0, 256, 'threshold', True))
    elif name == 'posterize':
        work = ImageOps.posterize(work, number(params['bits'], 1, 8, 'bits', True))
    elif name == 'color_jitter':
        work = ImageEnhance.Brightness(work).enhance(number(params['brightness'], 0, 4, 'brightness'))
        hue = number(params['hue'], -0.5, 0.5, 'hue')
        if hue:
            hh, ss, vv = work.convert('HSV').split()
            hh = hh.point([int(i + hue*255) % 256 for i in range(256)])
            work = Image.merge('HSV', (hh, ss, vv)).convert('RGB')
    if bounds:
        result = image.copy()
        result.paste(work, bounds)
    else:
        result = work
    return result, {'operation': name, 'params': params, 'region': region, 'seed': seed}
