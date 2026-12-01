import os

os.environ["DATABASE_URL"] = "sqlite:///./test_auditiq.db"
os.environ["AUDITIQ_API_KEY"] = "test-key"
# Remove any stale test DB before the app imports and creates its tables.
for _p in ("test_auditiq.db",):
    try:
        os.remove(_p)
    except FileNotFoundError:
        pass
