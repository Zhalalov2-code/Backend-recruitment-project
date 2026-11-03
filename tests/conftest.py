import os
import sys
from pathlib import Path

# Корень backend в PYTHONPATH
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("ALLOW_INSECURE_DEFAULTS", "true")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-acl")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_acl.db")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:5173")
