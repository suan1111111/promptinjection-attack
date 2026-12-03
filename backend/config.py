"""
PrivaSee 后端配置文件
统一管理所有服务的配置
"""

import os
from pathlib import Path

# 项目根目录
BACKEND_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_ROOT.parent

# Keep all model/runtime caches on the project drive and out of the user profile.
os.environ.setdefault('HF_HOME', str(PROJECT_ROOT / '.hf-cache'))
os.environ.setdefault('HF_MODULES_CACHE', str(PROJECT_ROOT / '.hf-cache' / 'modules'))
os.environ.setdefault('TRANSFORMERS_CACHE', str(PROJECT_ROOT / '.hf-cache' / 'transformers'))

# =============================================================================
# 服务端口配置
# =============================================================================
SERVER_HOST = '0.0.0.0'
SERVER_PORT = 5000  # 统一端口

# =============================================================================
# 文件存储路径
# =============================================================================
DATA_DIR = PROJECT_ROOT / 'data'
UPLOAD_FOLDER = DATA_DIR / 'uploads'
OUTPUT_FOLDER = DATA_DIR / 'outputs'

# OCR 专用目录
OCR_UPLOAD_FOLDER = UPLOAD_FOLDER / 'ocr'
OCR_OUTPUT_FOLDER = OUTPUT_FOLDER / 'ocr'

# Whisper 专用目录
WHISPER_UPLOAD_FOLDER = UPLOAD_FOLDER / 'audio'

# 确保目录存在
for folder in [UPLOAD_FOLDER, OUTPUT_FOLDER, OCR_UPLOAD_FOLDER, OCR_OUTPUT_FOLDER, WHISPER_UPLOAD_FOLDER]:
    os.makedirs(folder, exist_ok=True)

# =============================================================================
# 模型配置
# =============================================================================
MODELS_DIR = PROJECT_ROOT / 'models'
POPPLER_BIN = PROJECT_ROOT / 'tools' / 'poppler' / 'Library' / 'bin'

# DeepSeek-OCR 模型路径
DEEPSEEK_OCR_MODEL_PATH = MODELS_DIR / 'deepseek-ocr'

# OCR 模型自动卸载配置（空闲时自动释放显存）
OCR_AUTO_UNLOAD_TIMEOUT = 300  # 空闲超时时间（秒），默认 5 分钟后自动卸载
OCR_AUTO_UNLOAD_CHECK_INTERVAL = 30  # 检查间隔（秒）

# Whisper 模型配置
WHISPER_MODEL_SIZE = 'base'  # 可选: tiny, base, small, medium, large
WHISPER_MODELS_DIR = MODELS_DIR / 'whisper'
os.makedirs(WHISPER_MODELS_DIR, exist_ok=True)

# =============================================================================
# 文件上传限制
# =============================================================================
MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50MB

# =============================================================================
# 主记忆流 (Memory Stream) 配置
# =============================================================================
MEMORY_STREAM_DATA_DIR = DATA_DIR / 'memory_stream'
MEMORY_STREAM_EMBEDDING_MODEL = str(MODELS_DIR / 'paraphrase-multilingual-MiniLM-L12-v2')

# 确保目录存在
os.makedirs(MEMORY_STREAM_DATA_DIR, exist_ok=True)

# =============================================================================
# 日志配置
# =============================================================================
LOG_LEVEL = 'INFO'
LOG_FORMAT = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
LOG_FILE = BACKEND_ROOT / 'privasee_backend.log'
