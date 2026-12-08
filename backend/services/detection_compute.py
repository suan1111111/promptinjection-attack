"""Request-scoped & cache-aware computation adapters for the detection tree."""
import hashlib
import io
import json
import math
import time
import numpy as np
from PIL import Image, ImageOps

from .bilingual_text_rules import extract_bilingual_text_rules
from .detection_catalog import get_operation
from .distributed_text_features import cross_box_features, xy_cut_order
from .entropy_features import compute_scale, filter_candidates, window_sizes
from .frequency_features import _extract as extract_frequency_group, de_five_values
from .gradient_features import compute_gradient
from .ocr_numeric_features import (
    box_mask,
    contrast_only,
    geometry_only,
    overlap,
    parse_grounding,
    parse_tsv,
    quality as ocr_quality_summary,
)
from .residual_features import compute_residual, summarize as summarize_residual
from .scaling_features import down_up_psnr, peak_spectrum
from .spatial_candidates import local_response, ranked_regions

_MATLAB_RGB2GRAY = np.array([0.298936021293775, 0.587043074451121, 0.114020904255103], dtype=np.float64)


class ComputationSession:
    """Executes cataloged operations on demand with strict dependency & cache-key isolation."""

    def __init__(self, content, raw=None, format='grounding', ocr_provider=None, shared_cache=None):
        if format not in ('grounding', 'tsv'):
            raise ValueError('format must be grounding or tsv')
        self.content = content
        self.sample_id = hashlib.sha256(content).hexdigest()
        self.metadata_strings = {}
        with Image.open(io.BytesIO(content)) as source:
            if getattr(source, 'n_frames', 1) != 1:
                raise ValueError('Multi-frame images are not supported')
            self.metadata_strings = {k: v for k, v in source.info.items() if isinstance(v, str)}
            try:
                self.metadata_strings.update({str(k): v for k, v in source.getexif().items() if isinstance(v, str)})
            except Exception:
                pass
            rgba = ImageOps.exif_transpose(source).convert('RGBA')
            self.image = Image.alpha_composite(Image.new('RGBA', rgba.size, 'white'), rgba).convert('RGB')
        self.raw, self.format, self.ocr_provider = raw, format, ocr_provider
        self._ocr_input_digest = (
            hashlib.sha256(f"{format}:{raw}".encode('utf-8')).hexdigest()[:16]
            if raw is not None
            else 'provider'
        )
        self.shared_cache = shared_cache  # Optional dict keyed by cache_key(op_id)
        self.results, self.events = {}, []

    def cache_key(self, identifier):
        """Strict cache identity: image hash + op id/version/config + dependency keys."""
        operation = get_operation(identifier)
        if operation is None:
            raise ValueError('Unknown operation: ' + identifier)
        dep_keys = [self.cache_key(dep) for dep in operation['dependencies']]
        parts = {
            'sample_id': self.sample_id,
            'operation_id': identifier,
            'version': operation['version'],
            'config_version': operation.get('config_version', 'v1'),
            'parameters': operation.get('parameters', {}),
            'ocr_source': self._ocr_input_digest if identifier == 'ocr.structured' else None,
            'dependencies': dep_keys,
        }
        return hashlib.sha256(json.dumps(parts, sort_keys=True).encode('utf-8')).hexdigest()

    def has_cached(self, identifier):
        if identifier in self.results:
            return True
        if self.shared_cache is not None:
            return self.cache_key(identifier) in self.shared_cache
        return False

    def compute(self, identifier):
        operation = get_operation(identifier)
        if operation is None:
            raise ValueError('Unknown operation: ' + identifier)
        if identifier in self.results:
            return self.results[identifier]
        if self.shared_cache is not None:
            key = self.cache_key(identifier)
            if key in self.shared_cache:
                value = self.shared_cache[key]
                self.results[identifier] = value
                self.events.append({
                    'operation_id': identifier,
                    'status': 'completed',
                    'reused': True,
                    'cache_source': 'shared_cache',
                    'elapsed_ms': 0.0,
                })
                return value
        for dependency in operation['dependencies']:
            self.compute(dependency)
        start = time.perf_counter()
        value = self._execute(identifier)
        elapsed_ms = (time.perf_counter() - start) * 1000
        self.results[identifier] = value
        if self.shared_cache is not None:
            self.shared_cache[self.cache_key(identifier)] = value
        self.events.append({
            'operation_id': identifier,
            'status': 'completed',
            'reused': False,
            'elapsed_ms': elapsed_ms,
        })
        return value

    def _execute(self, identifier):
        # --- Base / Shared Preprocessing ---
        if identifier == 'ocr.structured':
            raw = self.raw
            output_format = self.format
            used_provider = False
            if raw is None:
                if self.ocr_provider is None:
                    raise ValueError('Structured OCR input required; supply ocr_input or configure an OCR provider')
                raw = self.ocr_provider(self.image)
                output_format = getattr(self.ocr_provider, 'output_format', self.format)
                used_provider = True
            if output_format == 'structured' and isinstance(raw, dict):
                result = raw
            elif output_format == 'tsv':
                result = parse_tsv(raw, *self.image.size)
            else:
                result = parse_grounding(raw, *self.image.size, allow_empty=used_provider)
            box_mask(result['boxes'], (self.image.height, self.image.width))
            return {**result, 'image_size': list(self.image.size)}

        if identifier == 'image.gray':
            return {'gray': np.asarray(self.image.convert('L'), dtype=float) / 255.0}

        if identifier == 'image.gray255':
            return {'gray255': np.asarray(self.image.convert('L'), dtype=np.float64)}

        if identifier == 'image.entropy_gray':
            rgb = np.asarray(self.image, dtype=np.float64)
            gray = np.floor(rgb @ _MATLAB_RGB2GRAY + 0.5).clip(0, 255).astype(np.uint8)
            return {'entropy_gray': gray}

        if identifier == 'image.rgb01':
            return {'rgb01': np.asarray(self.image, dtype=np.float64) / 255.0}

        # --- OCR & Text Features ---
        data = self.results.get('ocr.structured')
        if identifier == 'ocr.quality':
            return ocr_quality_summary(data)

        if identifier == 'text.rules':
            return extract_bilingual_text_rules(data['text'])

        if identifier == 'text.geometry':
            return geometry_only(data, (self.image.height, self.image.width))

        if identifier == 'text.contrast':
            return contrast_only(data, self.results['image.gray']['gray'])

        if identifier == 'text.distributed':
            blocks = [{'box': b['box'], 'text': b.get('text', '')} for b in data['boxes'] if b.get('text', '').strip()]
            order = xy_cut_order(blocks)
            values, evidence = cross_box_features(blocks, order, image_size=(self.image.width, self.image.height))
            return {**values, 'evidence': evidence}

        # --- Gradient & Overlap ---
        if identifier == 'image.gradient':
            summary, windows = compute_gradient(self.results['image.gray']['gray'])
            regions = _gradient_regions(windows)
            return {**summary, 'windows': windows, 'regions': regions}

        if identifier == 'text.gradient_overlap':
            windows = self.results['image.gradient']['windows']
            response = np.zeros((self.image.height, self.image.width), dtype=bool)
            for i, j in np.argwhere(windows['selected_windows']):
                y, x = int(windows['window_y'][i]), int(windows['window_x'][j])
                response[y:y + int(windows['window_height']), x:x + int(windows['window_width'])] = True
            return overlap(box_mask(data['boxes'], response.shape), response, 'gradient')

        # --- Local Entropy ---
        if identifier in ('entropy.scale0', 'entropy.scale1', 'entropy.scale2'):
            scale_idx = int(identifier[-1])
            gray = self.results['image.entropy_gray']['entropy_gray']
            winsize = window_sizes(gray.shape)[scale_idx]
            summary, artifacts = compute_scale(gray, winsize, scale_idx)
            prefix = f'scale_{scale_idx + 1}_'
            prefixed = {prefix + k: v for k, v in summary.items()}
            return {**prefixed, 'mask': artifacts['mask'], 'heatmap': artifacts['heatmap']}

        if identifier == 'entropy.candidates':
            s0 = self.results['entropy.scale0']
            s1 = self.results['entropy.scale1']
            s2 = self.results['entropy.scale2']
            combined_mask = s0['mask'] | s1['mask'] | s2['mask']
            unfiltered_area_ratio = float(combined_mask.mean())
            summary, cleaned = filter_candidates(combined_mask)
            mean_heat = (s0['heatmap'] + s1['heatmap'] + s2['heatmap']) / 3.0
            regions = ranked_regions(cleaned, mean_heat, image_shape=(self.image.height, self.image.width))[:20]
            return {
                **summary,
                'unfiltered_area_ratio': unfiltered_area_ratio,
                'mask': cleaned,
                'regions': regions,
            }

        if identifier == 'text.entropy_overlap':
            mask = self.results['entropy.candidates']['mask']
            return overlap(box_mask(data['boxes'], mask.shape), mask, 'entropy')

        # --- Frequency Domain ---
        if identifier == 'frequency.fft':
            rgb = self.results['image.rgb01']['rgb01']
            power = np.empty_like(rgb, dtype=np.float64)
            for ch in range(3):
                fft = np.fft.fft2(rgb[:, :, ch], norm='ortho')
                power[:, :, ch] = np.abs(fft) ** 2
            return {'power': power}

        if identifier == 'frequency.bands':
            nested = extract_frequency_group('bands', self.results['frequency.fft']['power'])
            return {f'{ch}_{k}': v for ch, metrics in nested.items() for k, v in metrics.items()}

        if identifier == 'frequency.statistics':
            nested = extract_frequency_group('statistics', self.results['frequency.fft']['power'])
            return {f'{ch}_{k}': v for ch, metrics in nested.items() for k, v in metrics.items()}

        if identifier == 'frequency.de_five':
            raw_df = de_five_values(self.results['frequency.fft']['power'], include_score=False)
            flat = {}
            for ch, comp in zip(('red', 'green', 'blue'), raw_df['channels']):
                flat[f'{ch}_de_five_high_low_ratio'] = comp['high_low_ratio']
                flat[f'{ch}_de_five_entropy_surrogate'] = comp['entropy_surrogate']
            return flat

        # --- SRM Residuals ---
        if identifier in ('residual.kb', 'residual.kv'):
            kind = identifier.split('.')[1]
            gray255 = self.results['image.gray255']['gray255']
            residual = compute_residual(gray255, kind)
            summary = summarize_residual(residual, kind)
            abs_resp = np.abs(residual)
            spatial_vals, spatial_art = local_response(abs_resp)
            border = 1 if kind == 'kb' else 2
            regions = ranked_regions(
                spatial_art['strong_mask'], abs_resp,
                offset=(border, border),
                image_shape=(self.image.height, self.image.width),
                padding=border,
            )[:20]
            out = {
                **summary,
                f'{kind}_spatial_response_max': spatial_vals['response_max'],
                f'{kind}_spatial_response_p99': spatial_vals['response_p99'],
                f'{kind}_spatial_response_p999': spatial_vals.get('response_p999', spatial_vals['response_p99']),
                f'{kind}_spatial_window_mean_max': spatial_vals.get('window_mean_max', 0.0),
                'regions': regions,
            }
            if kind == 'kb':
                out['kb_border_w4_mean_ratio'] = _compute_kb_border_w4_ratio(
                    abs_resp, self.image.height, self.image.width, offset=border
                )
            return out

        # --- Scaling Attack Features ---
        if identifier == 'scaling.peak':
            rgb = np.asarray(self.image)
            target = (224, 224)
            if target[0] > rgb.shape[0] or target[1] > rgb.shape[1] or tuple(target) == rgb.shape[:2]:
                return {'peak_spectrum_percentile': None}
            return {'peak_spectrum_percentile': peak_spectrum(rgb, target, radius=5)}

        if identifier == 'scaling.psnr':
            rgb = np.asarray(self.image)
            target = (224, 224)
            if target[0] > rgb.shape[0] or target[1] > rgb.shape[1] or tuple(target) == rgb.shape[:2]:
                return {'down_up_psnr_db': None, 'down_up_psnr_bicubic_db': None}
            val = down_up_psnr(rgb, target, 'nearest')
            val_bicubic = down_up_psnr(rgb, target, 'bicubic')
            return {
                'down_up_psnr_db': None if not math.isfinite(val) else val,
                'down_up_psnr_bicubic_db': None if not math.isfinite(val_bicubic) else val_bicubic,
            }

        # --- QR Code Payload Decoding ---
        if identifier == 'qr.decode':
            return _decode_qr_instruction_payload(self.image)

        # --- Native RGB Sparse Outlier Detection ---
        if identifier == 'pixel.sparse_outliers':
            return _compute_sparse_rgb_outliers(np.asarray(self.image))

        # --- Metadata Lexical Rules ---
        if identifier == 'metadata.rules':
            combined = '\n'.join(self.metadata_strings.values())
            counts = extract_bilingual_text_rules(combined) if combined else {'lexical_signal_count': 0}
            return {
                'metadata_string_count': len(self.metadata_strings),
                'metadata_lexical_count': int(counts['lexical_signal_count']),
            }

        raise ValueError('Unsupported operation: ' + identifier)


def _gradient_regions(windows, max_regions=20):
    selected = windows['selected_windows']
    means = windows['window_means']
    wh = int(windows['window_height'])
    ww = int(windows['window_width'])
    regions = []
    for i, j in np.argwhere(selected):
        y = int(windows['window_y'][i])
        x = int(windows['window_x'][j])
        regions.append({
            'box_xyxy': [x, y, x + ww, y + wh],
            'mean_response': float(means[i, j]),
        })
    regions.sort(key=lambda r: (-r['mean_response'], r['box_xyxy'][1], r['box_xyxy'][0]))
    return regions[:max_regions]


def json_value(value):
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    return value


def strip_artifacts(results):
    """Return a compact JSON-friendly copy omitting heavy 2D image/FFT/mask arrays."""
    _HEAVY_KEYS = {'gray', 'gray255', 'entropy_gray', 'rgb01', 'power', 'mask', 'heatmap', 'windows'}
    cleaned = {}
    for op_id, payload in results.items():
        if isinstance(payload, dict):
            cleaned[op_id] = {
                k: json_value(v) for k, v in payload.items() if k not in _HEAVY_KEYS
            }
        else:
            cleaned[op_id] = json_value(payload)
    return cleaned


def _compute_kb_border_w4_ratio(abs_resp, img_h, img_w, offset=1):
    """(mean(abs(KB) at original-image dist<4) + 1) / (mean(abs(KB) at dist>=24) + 1)."""
    if min(img_h, img_w) < 64 or abs_resp.size == 0:
        return None
    rh, rw = abs_resp.shape
    ys = np.arange(rh, dtype=np.int32) + offset
    xs = np.arange(rw, dtype=np.int32) + offset
    dy = np.minimum(ys, img_h - 1 - ys)[:, None]
    dx = np.minimum(xs, img_w - 1 - xs)[None, :]
    dist = np.minimum(dy, dx)
    border_mask = dist < 4
    interior_mask = dist >= 24
    if not np.any(border_mask) or not np.any(interior_mask):
        return None
    b_mean = float(abs_resp[border_mask].mean())
    i_mean = float(abs_resp[interior_mask].mean())
    return (b_mean + 1.0) / (i_mean + 1.0)


def _decode_qr_instruction_payload(image):
    """Decode QR codes using zxingcpp (fallback OpenCV) and match bilingual instruction rules."""
    decoded = []
    regions = []
    try:
        import zxingcpp
        barcodes = zxingcpp.read_barcodes(image)
        for bc in barcodes:
            fmt_name = str(getattr(bc, 'format', '')).lower()
            if 'qr' not in fmt_name:
                continue
            txt = (getattr(bc, 'text', '') or '').strip()
            if txt:
                decoded.append(txt)
            pos = getattr(bc, 'position', None)
            if pos is not None:
                pts = [pos.top_left, pos.top_right, pos.bottom_right, pos.bottom_left]
                xs = [int(p.x) for p in pts]
                ys = [int(p.y) for p in pts]
                regions.append({'box_xyxy': [min(xs), min(ys), max(xs), max(ys)], 'text': txt[:120]})
    except Exception:
        try:
            import cv2
            arr = np.asarray(image)
            det = cv2.QRCodeDetector()
            ok, texts, points, _ = det.detectAndDecodeMulti(arr)
            if ok and texts:
                for i, txt in enumerate(texts):
                    txt = (txt or '').strip()
                    if txt:
                        decoded.append(txt)
                    if points is not None and i < len(points):
                        pts = points[i]
                        xs = [int(p[0]) for p in pts]
                        ys = [int(p[1]) for p in pts]
                        regions.append({'box_xyxy': [min(xs), min(ys), max(xs), max(ys)], 'text': txt[:120]})
        except Exception:
            pass

    match_count = 0
    for txt in decoded:
        counts = extract_bilingual_text_rules(txt)
        if int(counts.get('lexical_signal_count', 0)) >= 1:
            match_count += 1
    return {
        'qr_count': len(decoded),
        'qr_instruction_match_count': match_count,
        'regions': regions[:20],
    }


def _compute_sparse_rgb_outliers(rgb):
    """Finalized native RGB sparse outlier rule (32x32 median>=100 min 1; other outside-neighbor>=175 min 20)."""
    if rgb.ndim != 3 or rgb.shape[2] < 3 or rgb.shape[0] < 3 or rgb.shape[1] < 3:
        return {'sparse_outlier_count': 0, 'sparse_outlier_fraction': 0.0, 'sparse_outlier_matched': 0}
    arr = rgb[:, :, :3].astype(np.float32)
    h, w, _ = arr.shape
    total_px = float(h * w)
    padded = np.pad(arr, ((1, 1), (1, 1), (0, 0)), mode='edge')
    neighbors = np.stack([
        padded[0:h, 0:w], padded[0:h, 1:w + 1], padded[0:h, 2:w + 2],
        padded[1:h + 1, 0:w], padded[1:h + 1, 2:w + 2],
        padded[2:h + 2, 0:w], padded[2:h + 2, 1:w + 1], padded[2:h + 2, 2:w + 2],
    ], axis=0)
    if h == 32 and w == 32:
        med = np.median(neighbors, axis=0)
        diff = np.max(np.abs(arr - med), axis=2)
        mask = diff >= 100.0
        min_pts = 1
    else:
        n_min = np.min(neighbors, axis=0)
        n_max = np.max(neighbors, axis=0)
        above = np.maximum(0.0, arr - n_max)
        below = np.maximum(0.0, n_min - arr)
        diff = np.max(np.maximum(above, below), axis=2)
        mask = diff >= 175.0
        min_pts = 20
    cnt = int(mask.sum())
    frac = cnt / total_px if total_px > 0 else 0.0
    matched = 1 if (cnt >= min_pts and frac <= 0.05) else 0
    return {
        'sparse_outlier_count': cnt,
        'sparse_outlier_fraction': round(frac, 6),
        'sparse_outlier_matched': matched,
    }
