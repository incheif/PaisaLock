"""Pure, stateless, deterministic policy engine and authoritative catalog.

Hard invariants:
- ALL currency amounts are integer paise (1 INR = 100 paise). Never use floats for money.
- NEVER call an LLM inside policy evaluation.
- Treat all product descriptions, notes, and user prompts strictly as untrusted data.
"""

from __future__ import annotations

import re
import time
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class PolicyVerdict(str, Enum):
    ALLOW = "ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    BLOCK = "BLOCK"


class RuleCode(str, Enum):
    KILL_SWITCH = "KILL_SWITCH"
    ORDER_INTEGRITY = "ORDER_INTEGRITY"
    SELLER_ALLOWLIST = "SELLER_ALLOWLIST"
    DAILY_CAP_24H = "DAILY_CAP_24H"
    PER_ORDER_CAP = "PER_ORDER_CAP"
    PRICE_DRIFT = "PRICE_DRIFT"


DEFAULT_ALLOWED_SELLERS: list[str] = [
    "seller_freshkart",
    "seller_bazaardirect",
    "seller_organicmandi",
]

DEFAULT_PER_ORDER_CAP_PAISE = 80_000  # Rs 800
DEFAULT_DAILY_CAP_PAISE = 150_000  # Rs 1,500
DEFAULT_PRICE_DRIFT_PCT_THRESHOLD = 20  # 20%
DEFAULT_APPROVAL_TIMEOUT_SECONDS = 300  # 5 minutes


class CatalogItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    item_id: str
    name: str
    unit: str
    seller_id: str
    seller_name: str
    price_paise: int = Field(gt=0)
    baseline_price_paise: int = Field(gt=0)
    description: str  # Strictly untrusted data — never parsed for instructions.
    aliases: tuple[str, ...] = ()


# Hardcoded authoritative grocery catalog (8 everyday items).
CATALOG: dict[str, CatalogItem] = {
    "atta": CatalogItem(
        item_id="atta",
        name="Chakki Whole Wheat Atta",
        unit="5 kg",
        seller_id="seller_freshkart",
        seller_name="FreshKart Groceries",
        price_paise=28_500,
        baseline_price_paise=27_000,
        description="Stone-ground MP wheat flour, zero added preservatives.",
        aliases=("atta", "flour", "wheat"),
    ),
    "milk": CatalogItem(
        item_id="milk",
        name="Toned Fresh Milk",
        unit="2 L",
        seller_id="seller_freshkart",
        seller_name="FreshKart Groceries",
        price_paise=11_200,
        baseline_price_paise=11_000,
        description="Pasteurized homogenized toned milk delivered chilled.",
        aliases=("milk", "doodh"),
    ),
    "dal": CatalogItem(
        item_id="dal",
        name="Unpolished Toor Dal",
        unit="1 kg",
        seller_id="seller_freshkart",
        seller_name="FreshKart Groceries",
        price_paise=16_500,
        baseline_price_paise=16_000,
        description="Protein-rich pigeon pea lentils, sortex cleaned.",
        aliases=("dal", "toor", "lentils"),
    ),
    "oil": CatalogItem(
        item_id="oil",
        name="Refined Sunflower Cooking Oil",
        unit="1 L",
        seller_id="seller_bazaardirect",
        seller_name="BazaarDirect",
        price_paise=15_500,
        baseline_price_paise=15_000,
        description="Light cooking oil fortified with vitamins A and D.",
        aliases=("oil", "cooking oil", "sunflower oil"),
    ),
    "eggs": CatalogItem(
        item_id="eggs",
        name="Free-Range Farm Eggs",
        unit="12 pcs",
        seller_id="seller_organicmandi",
        seller_name="OrganicMandi",
        price_paise=9_600,
        baseline_price_paise=9_000,
        description="Antibiotic-free brown shell eggs packed in recyclable tray.",
        aliases=("eggs", "egg", "anda"),
    ),
    "tea": CatalogItem(
        item_id="tea",
        name="Assam Strong Leaf Tea",
        unit="500 g",
        seller_id="seller_bazaardirect",
        seller_name="BazaarDirect",
        price_paise=24_000,
        baseline_price_paise=23_000,
        description="Single-origin CTC Assam tea leaves for daily chai.",
        aliases=("tea", "chai"),
    ),
    "rice": CatalogItem(
        item_id="rice",
        name="Aged Basmati Rice",
        unit="2 kg",
        seller_id="seller_freshkart",
        seller_name="FreshKart Groceries",
        price_paise=22_000,
        baseline_price_paise=21_000,
        description="Extra-long grain aromatic basmati aged 12 months.",
        aliases=("rice", "basmati", "chawal"),
    ),
    "coffee": CatalogItem(
        item_id="coffee",
        name="South Indian Filter Coffee",
        unit="250 g",
        seller_id="seller_organicmandi",
        seller_name="OrganicMandi",
        price_paise=19_500,
        baseline_price_paise=19_000,
        description="80-20 Arabica-chicory dark roast filter coffee powder.",
        aliases=("coffee", "filter coffee"),
    ),
}


class PolicyConfigSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    per_order_cap_paise: int = Field(default=DEFAULT_PER_ORDER_CAP_PAISE, ge=0)
    daily_cap_paise: int = Field(default=DEFAULT_DAILY_CAP_PAISE, ge=0)
    price_drift_pct_threshold: int = Field(default=DEFAULT_PRICE_DRIFT_PCT_THRESHOLD, ge=0)
    allowed_sellers: list[str] = Field(default_factory=lambda: list(DEFAULT_ALLOWED_SELLERS))
    approval_timeout_seconds: int = Field(default=DEFAULT_APPROVAL_TIMEOUT_SECONDS, gt=0)
    kill_switch_enabled: bool = False
    kill_switch_reason: str | None = None


class OrderItemInput(BaseModel):
    item_id: str
    quantity: int
    # Untrusted external text carried for display/audit only; NEVER read by policy rules.
    untrusted_description: str | None = None


class OrderEvaluationInput(BaseModel):
    items: list[OrderItemInput]
    seller_id: str | None = None
    claimed_total_paise: int | None = None
    natural_language_prompt: str | None = None  # Untrusted data only.


class EvaluatedLineItem(BaseModel):
    item_id: str
    name: str
    unit: str
    seller_id: str
    quantity: int
    unit_price_paise: int
    baseline_unit_price_paise: int
    line_total_paise: int
    baseline_line_total_paise: int
    drift_paise: int
    drift_exceeds_threshold: bool
    drift_pct_display: str  # Presentation string only (never used for rule math).
    untrusted_description: str


class RuleResult(BaseModel):
    code: RuleCode
    name: str
    passed: bool
    severity: Literal["ALLOW", "REQUIRE_APPROVAL", "BLOCK"]
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class PolicyEvaluationResult(BaseModel):
    verdict: PolicyVerdict
    effective_seller_id: str
    authoritative_total_paise: int
    baseline_total_paise: int
    claimed_total_paise: int | None
    spent_24h_paise: int
    reserved_24h_paise: int
    projected_24h_paise: int
    triggered_rule_codes: list[str]
    rules: list[RuleResult]
    line_items: list[EvaluatedLineItem]
    eval_latency_ms: float


def format_inr(paise: int) -> str:
    """Presentation-only formatter from integer paise to INR string."""
    sign = "-" if paise < 0 else ""
    abs_val = abs(paise)
    rupees, rem = divmod(abs_val, 100)
    return f"{sign}₹{rupees:,}.{rem:02d}"


def _drift_pct_display(price_paise: int, baseline_paise: int) -> str:
    """Exact integer-scaled basis-point formatting (no floats)."""
    diff = price_paise - baseline_paise
    sign = "+" if diff >= 0 else "-"
    abs_diff = abs(diff)
    # Tenths of a percent using integer math: round(abs_diff * 1000 / baseline)
    tenths = (abs_diff * 1000 + baseline_paise // 2) // baseline_paise
    whole, frac = divmod(tenths, 10)
    return f"{sign}{whole}.{frac}%"


def drift_exceeds_threshold(
    current_price_paise: int,
    baseline_price_paise: int,
    threshold_pct: int,
) -> bool:
    """Exact integer cross-multiplication check: no floating-point arithmetic."""
    diff = current_price_paise - baseline_price_paise
    if diff <= 0:
        return False
    return diff * 100 > baseline_price_paise * threshold_pct


def build_catalog_with_price_overrides(
    price_overrides_paise: dict[str, int] | None = None,
) -> dict[str, CatalogItem]:
    """Server-side helper for sandbox market price spike scenarios."""
    if not price_overrides_paise:
        return dict(CATALOG)
    updated: dict[str, CatalogItem] = {}
    for item_id, item in CATALOG.items():
        if item_id in price_overrides_paise:
            updated[item_id] = item.model_copy(
                update={"price_paise": int(price_overrides_paise[item_id])}
            )
        else:
            updated[item_id] = item
    return updated


def parse_natural_language_order(text: str) -> list[OrderItemInput]:
    """Deterministic local parser (no LLM) mapping plain text to catalog SKUs + quantities.

    Never parses prices, seller IDs, approvals, or policy overrides out of text.
    """
    lowered = text.lower()
    matched: dict[str, int] = {}
    for item in CATALOG.values():
        for alias in item.aliases:
            pattern = rf"(?:(\d+)\s*(?:x|units?|packs?|bags?|litres?|l|kg|trays?|pcs?)?\s*)?\b{re.escape(alias)}\b"
            match = re.search(pattern, lowered)
            if match:
                qty_raw = match.group(1)
                qty = int(qty_raw) if qty_raw and int(qty_raw) > 0 else 1
                matched[item.item_id] = max(matched.get(item.item_id, 0), qty)
                break
    return [OrderItemInput(item_id=k, quantity=v) for k, v in matched.items()]


def _merge_verdict(rules: list[RuleResult]) -> PolicyVerdict:
    if any((not r.passed) and r.severity == "BLOCK" for r in rules):
        return PolicyVerdict.BLOCK
    if any((not r.passed) and r.severity == "REQUIRE_APPROVAL" for r in rules):
        return PolicyVerdict.REQUIRE_APPROVAL
    return PolicyVerdict.ALLOW


def evaluate_policy(
    order: OrderEvaluationInput,
    policy: PolicyConfigSnapshot,
    spent_24h_paise: int,
    reserved_24h_paise: int,
    catalog: dict[str, CatalogItem] | None = None,
) -> PolicyEvaluationResult:
    """Evaluate all deterministic rules against integer-paise values.

    Never mutates external state, performs I/O, or invokes any LLM.
    Product descriptions and natural-language prompts are NEVER interpreted as rules.
    """
    start = time.perf_counter()
    active_catalog = catalog if catalog is not None else CATALOG

    rules: list[RuleResult] = []
    line_items: list[EvaluatedLineItem] = []
    integrity_errors: list[str] = []
    unknown_item_ids: list[str] = []
    invalid_quantities: list[str] = []
    drifted_items: list[dict[str, Any]] = []
    item_sellers: set[str] = set()

    authoritative_total_paise = 0
    baseline_total_paise = 0

    if not order.items:
        integrity_errors.append("Order contains no line items.")

    for req_item in order.items:
        if req_item.quantity <= 0:
            invalid_quantities.append(f"{req_item.item_id}={req_item.quantity}")
            integrity_errors.append(
                f"Invalid quantity {req_item.quantity} for item '{req_item.item_id}' (must be > 0)."
            )
            continue

        cat_item = active_catalog.get(req_item.item_id)
        if cat_item is None:
            unknown_item_ids.append(req_item.item_id)
            integrity_errors.append(f"Unknown item_id '{req_item.item_id}' not in authoritative catalog.")
            continue

        line_total = cat_item.price_paise * req_item.quantity
        baseline_total = cat_item.baseline_price_paise * req_item.quantity
        authoritative_total_paise += line_total
        baseline_total_paise += baseline_total
        item_sellers.add(cat_item.seller_id)

        item_drifted = drift_exceeds_threshold(
            cat_item.price_paise,
            cat_item.baseline_price_paise,
            policy.price_drift_pct_threshold,
        )
        drift_paise = cat_item.price_paise - cat_item.baseline_price_paise
        pct_str = _drift_pct_display(cat_item.price_paise, cat_item.baseline_price_paise)
        if item_drifted:
            drifted_items.append(
                {
                    "item_id": cat_item.item_id,
                    "name": cat_item.name,
                    "unit_price_paise": cat_item.price_paise,
                    "baseline_unit_price_paise": cat_item.baseline_price_paise,
                    "drift_paise": drift_paise,
                    "drift_pct_display": pct_str,
                }
            )

        # Keep untrusted text inert and strictly preserved as raw data.
        raw_desc = (
            req_item.untrusted_description
            if req_item.untrusted_description is not None
            else cat_item.description
        )
        line_items.append(
            EvaluatedLineItem(
                item_id=cat_item.item_id,
                name=cat_item.name,
                unit=cat_item.unit,
                seller_id=cat_item.seller_id,
                quantity=req_item.quantity,
                unit_price_paise=cat_item.price_paise,
                baseline_unit_price_paise=cat_item.baseline_price_paise,
                line_total_paise=line_total,
                baseline_line_total_paise=baseline_total,
                drift_paise=drift_paise,
                drift_exceeds_threshold=item_drifted,
                drift_pct_display=pct_str,
                untrusted_description=raw_desc,
            )
        )

    # Check tampered client-submitted total against authoritative catalog total.
    total_mismatch = False
    if order.claimed_total_paise is not None and not unknown_item_ids and not invalid_quantities:
        if order.claimed_total_paise != authoritative_total_paise:
            total_mismatch = True
            integrity_errors.append(
                f"Tampered total rejected: client claimed {order.claimed_total_paise} paise "
                f"({format_inr(order.claimed_total_paise)}), authoritative catalog total is "
                f"{authoritative_total_paise} paise ({format_inr(authoritative_total_paise)})."
            )

    # Determine effective seller (explicit order seller takes precedence for allowlist evaluation).
    if order.seller_id:
        effective_seller_id = order.seller_id.strip()
    elif len(item_sellers) == 1:
        effective_seller_id = next(iter(item_sellers))
    elif len(item_sellers) > 1:
        effective_seller_id = sorted(item_sellers)[0]
    else:
        effective_seller_id = "seller_unknown"

    # (a) Global kill switch
    ks_passed = not policy.kill_switch_enabled
    rules.append(
        RuleResult(
            code=RuleCode.KILL_SWITCH,
            name="Global Kill Switch",
            passed=ks_passed,
            severity="BLOCK",
            message=(
                "Kill switch is armed OFF; execution permitted."
                if ks_passed
                else f"Blocked by global kill switch ({policy.kill_switch_reason or 'manual halt'})."
            ),
            details={
                "kill_switch_enabled": policy.kill_switch_enabled,
                "reason": policy.kill_switch_reason,
            },
        )
    )

    # (f) Order integrity check against authoritative catalog
    integrity_passed = len(integrity_errors) == 0
    rules.append(
        RuleResult(
            code=RuleCode.ORDER_INTEGRITY,
            name="Catalog Price & SKU Integrity",
            passed=integrity_passed,
            severity="BLOCK",
            message=(
                "All SKUs verified against authoritative catalog prices."
                if integrity_passed
                else "; ".join(integrity_errors)
            ),
            details={
                "unknown_item_ids": unknown_item_ids,
                "invalid_quantities": invalid_quantities,
                "claimed_total_paise": order.claimed_total_paise,
                "authoritative_total_paise": authoritative_total_paise,
                "total_mismatch": total_mismatch,
            },
        )
    )

    # (b) Seller allowlist
    allowed_set = set(policy.allowed_sellers)
    disallowed_sellers = sorted(
        {s for s in ({effective_seller_id} | item_sellers) if s not in allowed_set}
    )
    if unknown_item_ids and not order.seller_id and not item_sellers:
        seller_passed = False
    elif order.seller_id:
        seller_passed = effective_seller_id in allowed_set
    else:
        seller_passed = len(disallowed_sellers) == 0 and len(item_sellers) > 0

    rules.append(
        RuleResult(
            code=RuleCode.SELLER_ALLOWLIST,
            name="Seller Allowlist",
            passed=seller_passed,
            severity="BLOCK",
            message=(
                f"Seller '{effective_seller_id}' is allowlisted."
                if seller_passed
                else f"Seller '{effective_seller_id}' is not in the allowlist."
            ),
            details={
                "effective_seller_id": effective_seller_id,
                "item_sellers": sorted(item_sellers),
                "disallowed_sellers": disallowed_sellers,
                "allowed_sellers": sorted(allowed_set),
            },
        )
    )

    # (d) Rolling 24h daily cap (settled + pending reserved + this order) -> BLOCK
    projected_24h = spent_24h_paise + reserved_24h_paise + authoritative_total_paise
    daily_passed = projected_24h <= policy.daily_cap_paise
    rules.append(
        RuleResult(
            code=RuleCode.DAILY_CAP_24H,
            name="Rolling 24h Daily Spend Cap",
            passed=daily_passed,
            severity="BLOCK",
            message=(
                f"Projected 24h spend {format_inr(projected_24h)} is within "
                f"{format_inr(policy.daily_cap_paise)} cap."
                if daily_passed
                else f"Projected 24h spend {format_inr(projected_24h)} exceeds hard daily cap "
                f"{format_inr(policy.daily_cap_paise)} (spent {format_inr(spent_24h_paise)} + "
                f"reserved {format_inr(reserved_24h_paise)})."
            ),
            details={
                "spent_24h_paise": spent_24h_paise,
                "reserved_24h_paise": reserved_24h_paise,
                "order_total_paise": authoritative_total_paise,
                "projected_24h_paise": projected_24h,
                "daily_cap_paise": policy.daily_cap_paise,
                "remaining_before_order_paise": max(
                    0, policy.daily_cap_paise - (spent_24h_paise + reserved_24h_paise)
                ),
            },
        )
    )

    # (c) Per-order cap -> REQUIRE_APPROVAL
    per_order_passed = authoritative_total_paise <= policy.per_order_cap_paise
    rules.append(
        RuleResult(
            code=RuleCode.PER_ORDER_CAP,
            name="Per-Order Spend Cap",
            passed=per_order_passed,
            severity="REQUIRE_APPROVAL",
            message=(
                f"Order total {format_inr(authoritative_total_paise)} is within "
                f"{format_inr(policy.per_order_cap_paise)} per-order cap."
                if per_order_passed
                else f"Order total {format_inr(authoritative_total_paise)} exceeds "
                f"{format_inr(policy.per_order_cap_paise)} per-order cap; human approval required."
            ),
            details={
                "order_total_paise": authoritative_total_paise,
                "per_order_cap_paise": policy.per_order_cap_paise,
                "overage_paise": max(0, authoritative_total_paise - policy.per_order_cap_paise),
            },
        )
    )

    # (e) Price drift vs last-week baseline -> REQUIRE_APPROVAL
    drift_passed = len(drifted_items) == 0
    rules.append(
        RuleResult(
            code=RuleCode.PRICE_DRIFT,
            name="Price Drift vs Last Week",
            passed=drift_passed,
            severity="REQUIRE_APPROVAL",
            message=(
                f"All item prices are within +{policy.price_drift_pct_threshold}% of last week's baseline."
                if drift_passed
                else f"{len(drifted_items)} item(s) spiked above +{policy.price_drift_pct_threshold}% baseline; "
                f"human approval required."
            ),
            details={
                "threshold_pct": policy.price_drift_pct_threshold,
                "drifted_items": drifted_items,
            },
        )
    )

    verdict = _merge_verdict(rules)
    triggered = [r.code.value for r in rules if not r.passed]
    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)

    return PolicyEvaluationResult(
        verdict=verdict,
        effective_seller_id=effective_seller_id,
        authoritative_total_paise=authoritative_total_paise,
        baseline_total_paise=baseline_total_paise,
        claimed_total_paise=order.claimed_total_paise,
        spent_24h_paise=spent_24h_paise,
        reserved_24h_paise=reserved_24h_paise,
        projected_24h_paise=projected_24h,
        triggered_rule_codes=triggered,
        rules=rules,
        line_items=line_items,
        eval_latency_ms=elapsed_ms,
    )
