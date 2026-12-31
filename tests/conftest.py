import os

# the parameter catalog is downloaded: the unit tests use the small one of test_catalog.py instead
os.environ.setdefault("UBMCP_CATALOG", "off")
os.environ.setdefault("UBMCP_CACHE", os.path.join(os.path.dirname(__file__), "no-cache"))
os.environ.setdefault("UBMCP_TEST", "1")
