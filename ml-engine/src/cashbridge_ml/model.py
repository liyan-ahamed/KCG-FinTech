"""Construction of the classifier for future reconciliation experiments."""

from xgboost import XGBClassifier


def build_classifier() -> XGBClassifier:
    """Create an unfitted CPU classifier for match versus non-match labels."""
    return XGBClassifier(device="cpu", tree_method="hist", random_state=42)
