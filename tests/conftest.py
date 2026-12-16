import os

# Existing workspace tests exercise the campaign add-on; enable it for the suite.
os.environ.setdefault("OIKKO_FEATURE_CAMPAIGNS", "1")
