from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


class CategoryClassifier:
    def __init__(self, rules_path: Path) -> None:
        self.rules_path = rules_path
        self.rules = self._load_rules()

    def _load_rules(self) -> dict[str, Any]:
        if not self.rules_path.exists():
            return {}
        with self.rules_path.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def classify(self, merchant: str, item_desc: str) -> tuple[str, float, str]:
        merchant = merchant or ""
        item_desc = item_desc or ""

        exact = self.rules.get("merchant_exact", {})
        if merchant in exact:
            hit = exact[merchant]
            return hit.get("category", "uncategorized"), float(hit.get("confidence", 1.0)), "exact_merchant"

        for rule in self.rules.get("merchant_keywords", []):
            keyword = str(rule.get("keyword", "")).strip()
            if keyword and (keyword in merchant or keyword in item_desc):
                return (
                    str(rule.get("category", "uncategorized")),
                    float(rule.get("confidence", 0.8)),
                    f"keyword:{keyword}",
                )

        # TODO: call LLM fallback when confidence < 0.75.
        fallback = self.rules.get("fallback", {})
        return (
            str(fallback.get("category", "uncategorized")),
            float(fallback.get("confidence", 0.0)),
            "fallback",
        )
