import os, sys
os.environ.setdefault("BTL_DB_PATH", ":memory:")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
