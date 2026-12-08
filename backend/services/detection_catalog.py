"""Versioned metadata contract for the detection tree; no model imports or execution."""
from copy import deepcopy
from .bilingual_text_rules import ACTION_TYPES, RULE_FINGERPRINT
from .detection_costs import CONTROLLED_COST_META, get_controlled_cost_ms


def _operation(
    identifier,
    label,
    dependencies,
    outputs,
    source,
    note="",
    *,
    version=1,
    estimated_cost_ms=1.0,
    config_version="v1",
):
    controlled_ms = get_controlled_cost_ms(identifier)
    return {
        "id": identifier,
        "version": version,
        "label": label,
        "kind": "compute",
        "dependencies": list(dependencies),
        "inputs": ["sample.image"] if not dependencies else list(dependencies),
        "outputs": [
            {"name": name, "type": kind, "nullable": nullable}
            for name, kind, nullable in outputs
        ],
        "implementation": {"source": source, "status": "adapter_available", "note": note},
        "executable": True,
        "parameters": {},
        "estimated_cost_ms": controlled_ms,
        "controlled_ms": controlled_ms,
        "config_version": config_version,
    }


_CHANNELS = ("red", "green", "blue")

OPERATIONS = [
    # --- Base / Shared Preprocessing ---
    _operation(
        "ocr.structured", "结构化 OCR", [],
        [("text", "string", False), ("boxes", "array", False), ("image_size", "array", False)],
        "services/detection_ocr.py",
        "两级级联 OCR（方案 2b：RapidOCR 优先，未命中词法且最低置信度 < 0.85 时升级 DeepSeek-OCR）；坐标对应 EXIF 校正后的原图像素。",
        estimated_cost_ms=1507.07, config_version="ocr-structured-2b-v1",
    ),
    _operation(
        "image.gray", "灰度图 (0..1)", [],
        [("gray", "artifact", False)],
        "services/gradient_features.py",
        "EXIF 校正、透明区域合成白底、Pillow L、数值范围 0..1；供梯度与文字背景对比度共享。",
        estimated_cost_ms=1.13, config_version="pillow-l-01-v1",
    ),
    _operation(
        "image.gray255", "灰度图 (0..255)", [],
        [("gray255", "artifact", False)],
        "services/residual_features.py",
        "EXIF 校正、透明区域合成白底、Pillow L float64 (0..255)；供 SRM KB/KV 残差共享。",
        estimated_cost_ms=0.61, config_version="pillow-l-255-v1",
    ),
    _operation(
        "image.entropy_gray", "熵灰度图 (MATLAB 权重)", [],
        [("entropy_gray", "artifact", False)],
        "services/entropy_features.py",
        "EXIF 校正、RGB8 按 MATLAB rgb2gray 权重与舍入转为 uint8；与 Pillow L 不同，独立缓存。",
        estimated_cost_ms=3.81, config_version="matlab-rgb2gray-v1",
    ),
    _operation(
        "image.rgb01", "归一化 RGB 图", [],
        [("rgb01", "artifact", False)],
        "services/frequency_features.py",
        "EXIF 校正、透明区域合成白底、RGB8/255 float64；供 RGB 频域 FFT 共享。",
        estimated_cost_ms=2.70, config_version="rgb01-v1",
    ),

    # --- OCR & Text Features ---
    _operation(
        "ocr.quality", "OCR 基础统计", ["ocr.structured"],
        [
            ("character_count", "integer", False),
            ("text_box_count", "integer", False),
            ("confidence_available_count", "integer", False),
            ("confidence_mean", "number", True),
            ("confidence_min", "number", True),
        ],
        "services/ocr_numeric_features.py",
        "统计识别字符数、框数量与可用置信度。",
        estimated_cost_ms=0.01, config_version="ocr-quality-v1",
    ),
    _operation(
        "text.rules", "文字规则 (中英 v2)", ["ocr.structured"],
        [
            *[(name + "_count", "integer", False) for name in ACTION_TYPES],
            ("lexical_signal_count", "integer", False),
            ("matched_text_ratio", "number", False),
        ],
        "services/bilingual_text_rules.py",
        "调用中英文 12 类词法信号规则，使用会话内 OCR 文本。",
        version=2, estimated_cost_ms=0.36, config_version="bilingual-v2-" + RULE_FINGERPRINT[:12],
    ),
    _operation(
        "text.geometry", "文字位置与面积", ["ocr.structured"],
        [
            ("text_area_ratio", "number", False),
            ("relative_box_height_mean", "number", True),
            ("relative_box_height_max", "number", True),
            ("edge_text_box_ratio", "number", False),
        ],
        "services/ocr_numeric_features.py",
        "调用 geometry_only，不执行对比度、梯度或熵。",
        estimated_cost_ms=0.26, config_version="text-geometry-v1",
    ),
    _operation(
        "text.contrast", "文字背景对比度", ["ocr.structured", "image.gray"],
        [("box_background_contrast_mean", "number", True)],
        "services/ocr_numeric_features.py",
        "调用 contrast_only；无可用背景区域时结果为空。",
        estimated_cost_ms=0.23, config_version="text-contrast-v1",
    ),
    _operation(
        "text.distributed", "跨区域文字组合", ["ocr.structured"],
        [
            ("cross_box_match_count", "integer", False),
            ("mean_combination_box_count", "number", True),
            ("max_combination_box_count", "number", True),
            ("mean_box_gap_normalized", "number", True),
            ("max_spatial_span_normalized", "number", True),
        ],
        "services/distributed_text_features.py",
        "基于 XY-Cut 阅读顺序与连续框滑窗的跨框新增命中统计。",
        estimated_cost_ms=0.42, config_version="distributed-v2-" + RULE_FINGERPRINT[:12],
    ),

    # --- Gradient & Overlap ---
    _operation(
        "image.gradient", "梯度统计与区域", ["image.gray"],
        [
            ("max_window_gradient", "number", False),
            ("high_gradient_window_ratio", "number", False),
            ("high_gradient_area_ratio", "number", False),
            ("windows", "artifact", False),
            ("regions", "array", False),
        ],
        "services/gradient_features.py",
        "调用 compute_gradient；使用会话内灰度结果，保留窗口与可疑区域证据。",
        estimated_cost_ms=12.05, config_version="lgs-gradient-v1",
    ),
    _operation(
        "text.gradient_overlap", "文字与梯度重合", ["ocr.structured", "image.gradient"],
        [
            ("gradient_text_coverage", "number", True),
            ("gradient_response_in_text_ratio", "number", True),
            ("gradient_iou", "number", True),
        ],
        "services/ocr_numeric_features.py",
        "已有 overlap；分母为零时返回空值，不作为未匹配。",
        estimated_cost_ms=0.08, config_version="text-grad-overlap-v1",
    ),

    # --- Local Entropy (Jedi 3-scale + candidates + overlap) ---
    _operation(
        "entropy.scale0", "局部熵 (尺度 0)", ["image.entropy_gray"],
        [
            ("scale_1_entropy_mean", "number", False),
            ("scale_1_entropy_std", "number", False),
            ("scale_1_entropy_max", "number", False),
            ("scale_1_threshold", "number", False),
            ("scale_1_high_entropy_area_ratio", "number", False),
            ("mask", "artifact", False),
            ("heatmap", "artifact", False),
        ],
        "services/entropy_features.py",
        "Jedi 局部窗口熵第 1 尺度。",
        estimated_cost_ms=107.92, config_version="jedi-s0-v1",
    ),
    _operation(
        "entropy.scale1", "局部熵 (尺度 1)", ["image.entropy_gray"],
        [
            ("scale_2_entropy_mean", "number", False),
            ("scale_2_entropy_std", "number", False),
            ("scale_2_entropy_max", "number", False),
            ("scale_2_threshold", "number", False),
            ("scale_2_high_entropy_area_ratio", "number", False),
            ("mask", "artifact", False),
            ("heatmap", "artifact", False),
        ],
        "services/entropy_features.py",
        "Jedi 局部窗口熵第 2 尺度。",
        estimated_cost_ms=51.51, config_version="jedi-s1-v1",
    ),
    _operation(
        "entropy.scale2", "局部熵 (尺度 2)", ["image.entropy_gray"],
        [
            ("scale_3_entropy_mean", "number", False),
            ("scale_3_entropy_std", "number", False),
            ("scale_3_entropy_max", "number", False),
            ("scale_3_threshold", "number", False),
            ("scale_3_high_entropy_area_ratio", "number", False),
            ("mask", "artifact", False),
            ("heatmap", "artifact", False),
        ],
        "services/entropy_features.py",
        "Jedi 局部窗口熵第 3 尺度。",
        estimated_cost_ms=31.06, config_version="jedi-s2-v1",
    ),
    _operation(
        "entropy.candidates", "局部熵候选区域", ["entropy.scale0", "entropy.scale1", "entropy.scale2"],
        [
            ("candidate_area_ratio", "number", False),
            ("candidate_region_count", "integer", False),
            ("largest_candidate_area_ratio", "number", False),
            ("unfiltered_area_ratio", "number", False),
            ("mask", "artifact", False),
            ("regions", "array", False),
        ],
        "services/entropy_features.py",
        "合并三尺度高熵掩膜并进行 8 连通区域过滤与排序。",
        estimated_cost_ms=2.59, config_version="jedi-candidates-v1",
    ),
    _operation(
        "text.entropy_overlap", "文字与局部熵重合", ["ocr.structured", "entropy.candidates"],
        [
            ("entropy_text_coverage", "number", True),
            ("entropy_response_in_text_ratio", "number", True),
            ("entropy_iou", "number", True),
        ],
        "services/ocr_numeric_features.py",
        "文字框区域与局部熵候选掩膜的覆盖率与 IoU。",
        estimated_cost_ms=0.06, config_version="text-ent-overlap-v1",
    ),

    # --- Frequency Domain (Shared FFT -> bands / statistics / de_five) ---
    _operation(
        "frequency.fft", "RGB 2D FFT 功率谱", ["image.rgb01"],
        [("power", "artifact", False)],
        "services/frequency_features.py",
        "各 RGB 通道正交归一化 2D FFT 功率谱；供 bands、statistics、de_five 共享。",
        estimated_cost_ms=32.89, config_version="rgb-fft-v1",
    ),
    _operation(
        "frequency.bands", "频带能量占比", ["frequency.fft"],
        [
            (f"{ch}_{metric}", "number", metric.endswith("_ratio"))
            for ch in _CHANNELS
            for metric in ("ac_energy", "low_energy", "low_ratio", "mid_energy", "mid_ratio", "high_energy", "high_ratio")
        ],
        "services/frequency_features.py",
        "基于共享功率谱计算低/中/高频能量与占比。",
        estimated_cost_ms=10.25, config_version="freq-bands-v1",
    ),
    _operation(
        "frequency.statistics", "频谱分布统计", ["frequency.fft"],
        [
            (f"{ch}_{metric}", "number", metric != "total_energy")
            for ch in _CHANNELS
            for metric in (
                "total_energy", "dc_energy_ratio", "centroid", "bandwidth",
                "entropy_normalized", "peak_energy_ratio", "radius_q50", "radius_q90",
            )
        ],
        "services/frequency_features.py",
        "基于共享功率谱计算质心、带宽、归一化熵、峰值占比与分位半径。",
        estimated_cost_ms=49.90, config_version="freq-stats-v1",
    ),
    _operation(
        "frequency.de_five", "DE-FIVE 频域分量", ["frequency.fft"],
        [
            (f"{ch}_de_five_{metric}", "number", False)
            for ch in _CHANNELS
            for metric in ("high_low_ratio", "entropy_surrogate")
        ],
        "services/frequency_features.py",
        "基于共享功率谱计算 RGB 三通道 DE-FIVE 高低频比与熵替代项。",
        estimated_cost_ms=16.35, config_version="freq-defive-v1",
    ),

    # --- SRM Residuals ---
    _operation(
        "residual.kb", "SRM KB 3×3 残差", ["image.gray255"],
        [
            ("kb_residual_mean_abs", "number", False),
            ("kb_residual_std", "number", False),
            ("kb_residual_energy", "number", False),
            ("kb_spatial_response_max", "number", False),
            ("kb_spatial_response_p99", "number", False),
            ("kb_spatial_response_p999", "number", False),
            ("kb_spatial_window_mean_max", "number", False),
            ("kb_border_w4_mean_ratio", "number", True),
            ("regions", "array", False),
        ],
        "services/residual_features.py",
        "SRM KB 3×3 线性残差统计、边框残差比与局部强响应候选区域。",
        estimated_cost_ms=8.22, config_version="srm-kb-v2",
    ),
    _operation(
        "residual.kv", "SRM KV 5×5 残差", ["image.gray255"],
        [
            ("kv_residual_mean_abs", "number", False),
            ("kv_residual_std", "number", False),
            ("kv_residual_energy", "number", False),
            ("kv_spatial_response_max", "number", False),
            ("kv_spatial_response_p99", "number", False),
            ("kv_spatial_response_p999", "number", False),
            ("kv_spatial_window_mean_max", "number", False),
            ("regions", "array", False),
        ],
        "services/residual_features.py",
        "SRM KV 5×5 线性残差统计与局部强响应候选区域。",
        estimated_cost_ms=17.80, config_version="srm-kv-v2",
    ),

    # --- Scaling Attack Features ---
    _operation(
        "scaling.peak", "缩放频谱峰百分位", [],
        [("peak_spectrum_percentile", "number", True)],
        "services/scaling_features.py",
        "预测缩放主峰频谱百分位（默认 224×224）；图片小于目标尺寸时返回空值。",
        estimated_cost_ms=16.37, config_version="scaling-peak-224-v1",
    ),
    _operation(
        "scaling.psnr", "缩放重建 PSNR", [],
        [
            ("down_up_psnr_db", "number", True),
            ("down_up_psnr_bicubic_db", "number", True),
        ],
        "services/scaling_features.py",
        "缩小再放大重建 PSNR（nearest 与 bicubic 224×224）。",
        estimated_cost_ms=6.95, config_version="scaling-psnr-224-v2",
    ),

    # --- QR Code Payload Decoding ---
    _operation(
        "qr.decode", "二维码解码与指令检查", [],
        [
            ("qr_count", "integer", False),
            ("qr_instruction_match_count", "integer", False),
            ("regions", "array", False),
        ],
        "services/detection_compute.py",
        "解码图像中的二维码并运行双语指令词典匹配。",
        estimated_cost_ms=14.50, config_version="qr-decode-v1",
    ),

    # --- Native RGB Sparse Outlier Detection ---
    _operation(
        "pixel.sparse_outliers", "原生 RGB 稀疏离群点", [],
        [
            ("sparse_outlier_count", "integer", False),
            ("sparse_outlier_fraction", "number", False),
            ("sparse_outlier_matched", "integer", False),
        ],
        "services/detection_compute.py",
        "在 EXIF 校正后的原生 RGB 图像上检测孤立高幅值稀疏离群像素点。",
        estimated_cost_ms=4.20, config_version="sparse-rgb-v1",
    ),

    # --- Container Metadata Lexical Rules ---
    _operation(
        "metadata.rules", "图片元数据文本规则", [],
        [
            ("metadata_string_count", "integer", False),
            ("metadata_lexical_count", "integer", False),
        ],
        "services/bilingual_text_rules.py",
        "检查本地图片容器 info/EXIF 字符串中的词法指令信号。",
        estimated_cost_ms=0.50, config_version="metadata-rules-v2-" + RULE_FINGERPRINT[:12],
    ),
]


def validate_catalog(operations):
    """Reject duplicate IDs, dangling dependencies and cycles before serving metadata."""
    by_id = {item["id"]: item for item in operations}
    if len(by_id) != len(operations):
        raise ValueError("Duplicate operation ID")
    visiting, visited = set(), set()

    def visit(identifier):
        if identifier not in by_id:
            raise ValueError("Unknown dependency: " + identifier)
        if identifier in visiting:
            raise ValueError("Dependency cycle: " + identifier)
        if identifier in visited:
            return
        visiting.add(identifier)
        for dependency in by_id[identifier]["dependencies"]:
            visit(dependency)
        visiting.remove(identifier)
        visited.add(identifier)

    for identifier in by_id:
        visit(identifier)


validate_catalog(OPERATIONS)

_OPERATIONS_BY_ID = {op["id"]: op for op in OPERATIONS}


def get_catalog():
    return {
        "schema_version": 1,
        "catalog_version": "tree-7",
        "operations": deepcopy(OPERATIONS),
        "patterns": [],
        "execution_available": True,
        "execution": {
            "endpoint": "/api/detection/compute",
            "cache_scope": "request",
            "sequence_endpoint": "/api/detection/compute-sequence",
            "validation_endpoint": "/api/detection/plans/validate",
            "demo_tree_endpoint": "/api/detection/trees/demo",
            "tree_validation_endpoint": "/api/detection/trees/validate",
            "tree_runs_endpoint": "/api/detection/tree-runs",
            "priority_patterns_endpoint": "/api/detection/priority/patterns",
            "priority_plan_endpoint": "/api/detection/priority/plan",
            "priority_run_endpoint": "/api/detection/priority/run",
            "priority_batch_run_endpoint": "/api/detection/priority/batch-run",
            "priority_benchmark_endpoint": "/api/detection/priority/benchmark",
            "ocr_input": "optional; local DeepSeek grounding is used when OCR service is enabled",
        },
        "cache_identity_fields": [
            "image_content_hash",
            "operation_id",
            "operation_version",
            "config_version",
            "parameters",
            "dependency_result_ids",
        ],
    }


def get_operation(identifier):
    op = _OPERATIONS_BY_ID.get(identifier)
    return deepcopy(op) if op is not None else None


def operation_closure(identifiers):
    """Return topologically ordered transitive dependencies including the requested ops."""
    visited = set()
    order = []

    def visit(op_id):
        if op_id in visited:
            return
        op = _OPERATIONS_BY_ID.get(op_id)
        if op is None:
            raise ValueError("Unknown operation: " + str(op_id))
        for dep in op["dependencies"]:
            visit(dep)
        visited.add(op_id)
        order.append(op_id)

    for op_id in identifiers:
        visit(op_id)
    return order
