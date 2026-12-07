import math
import json
import hmac
import hashlib
import re
from decimal import Decimal, ROUND_HALF_UP, getcontext
from datetime import datetime, timedelta
from statistics import mean
from urllib.parse import urlencode

getcontext().prec = 8  # Set decimal precision for financial calculations

# --- Domain Constants ---
TIKTOK_SHOP_COMMISSION_RATE = Decimal('0.05')  # 5% default commission
AFFILIATE_COMMISSION_RATE = Decimal('0.03')    # 3% affiliate/creator
PLATFORM_FEE_RATE = Decimal('0.02')            # 2% platform fee
DEFAULT_CURRENCY = 'USD'
MIN_MARGIN_ALERT_THRESHOLD = Decimal('0.10')   # 10% margin alert threshold

# --- Helper Functions ---

def to_decimal(val) -> Decimal:
    """Convert value to Decimal safely."""
    if isinstance(val, Decimal):
        return val
    try:
        return Decimal(str(val))
    except Exception:
        raise ValueError(f"Invalid decimal value: {val}")

def round_money(val: Decimal) -> Decimal:
    """Round to 2 decimal places using bankers rounding."""
    return val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

def calculate_order_margin(
    sale_price: Decimal,
    product_cost: Decimal,
    shipping_cost: Decimal,
    shipping_subsidy: Decimal,
    tax_rate: Decimal,
    commission_rate: Decimal = TIKTOK_SHOP_COMMISSION_RATE,
    affiliate_rate: Decimal = AFFILIATE_COMMISSION_RATE,
    platform_fee_rate: Decimal = PLATFORM_FEE_RATE,
) -> dict:
    """
    Calculate the margin breakdown for a TikTok Shop order.
    Returns a dict with detailed breakdown.
    """
    sale_price = to_decimal(sale_price)
    product_cost = to_decimal(product_cost)
    shipping_cost = to_decimal(shipping_cost)
    shipping_subsidy = to_decimal(shipping_subsidy)
    tax_rate = to_decimal(tax_rate)

    gross_revenue = sale_price
    commission = round_money(gross_revenue * commission_rate)
    affiliate_commission = round_money(gross_revenue * affiliate_rate)
    platform_fee = round_money(gross_revenue * platform_fee_rate)
    taxes = round_money(gross_revenue * tax_rate)
    net_shipping_cost = shipping_cost - shipping_subsidy
    net_shipping_cost = round_money(net_shipping_cost)
    total_cost = product_cost + net_shipping_cost + commission + affiliate_commission + platform_fee + taxes
    total_cost = round_money(total_cost)
    margin = gross_revenue - total_cost
    margin = round_money(margin)
    margin_pct = (margin / gross_revenue * 100) if gross_revenue > 0 else Decimal('0.0')
    margin_pct = round_money(margin_pct)

    return {
        "gross_revenue": float(gross_revenue),
        "product_cost": float(product_cost),
        "shipping_cost": float(shipping_cost),
        "shipping_subsidy": float(shipping_subsidy),
        "net_shipping_cost": float(net_shipping_cost),
        "commission": float(commission),
        "affiliate_commission": float(affiliate_commission),
        "platform_fee": float(platform_fee),
        "taxes": float(taxes),
        "total_cost": float(total_cost),
        "margin": float(margin),
        "margin_pct": float(margin_pct),
        "currency": DEFAULT_CURRENCY,
        "status": "ok" if margin_pct >= MIN_MARGIN_ALERT_THRESHOLD * 100 else "low_margin_alert"
    }

def reconcile_shipping_subsidies(
    shipping_cost: Decimal,
    shipping_subsidy: Decimal,
    expected_subsidy: Decimal
) -> dict:
    """
    Reconcile actual vs expected shipping subsidy.
    Returns dict with discrepancy and actionable status.
    """
    shipping_cost = to_decimal(shipping_cost)
    shipping_subsidy = to_decimal(shipping_subsidy)
    expected_subsidy = to_decimal(expected_subsidy)
    discrepancy = shipping_subsidy - expected_subsidy
    discrepancy = round_money(discrepancy)
    status = "matched" if abs(discrepancy) < Decimal('0.01') else "discrepancy_found"
    return {
        "shipping_cost": float(shipping_cost),
        "actual_subsidy": float(shipping_subsidy),
        "expected_subsidy": float(expected_subsidy),
        "discrepancy": float(discrepancy),
        "status": status
    }

def analyze_order_profitability(
    sale_price: Decimal,
    product_cost: Decimal,
    shipping_cost: Decimal,
    shipping_subsidy: Decimal,
    tax_rate: Decimal,
    is_returned: bool
) -> dict:
    """
    Analyze order profitability, including return impact and CPA floor.
    """
    margin_info = calculate_order_margin(
        sale_price, product_cost, shipping_cost, shipping_subsidy, tax_rate
    )
    cpa_floor = round_money(to_decimal(sale_price) * Decimal('0.15'))  # 15% CPA floor
    return_penalty = round_money(to_decimal(product_cost) * Decimal('0.10'))  # 10% restocking/return penalty
    if is_returned:
        margin_info['margin'] = float(round_money(to_decimal(margin_info['margin']) - return_penalty))
        margin_info['return_penalty'] = float(return_penalty)
        margin_info['status'] = "returned_loss" if margin_info['margin'] < 0 else "returned_adjusted"
    margin_info['cpa_floor'] = float(cpa_floor)
    margin_info['profitable'] = margin_info['margin'] > cpa_floor
    return margin_info

def verify_hmac_signature(payload: dict, secret: str, signature: str) -> bool:
    """
    Verify HMAC SHA256 signature for webhook payload.
    """
    payload_bytes = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    computed = hmac.new(secret.encode('utf-8'), payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(computed, signature)

def classify_tiktok_event(event_type: str) -> str:
    """
    Classify TikTok webhook event type to action.
    """
    mapping = {
        "invoice.payment_failed": "analyze_order_profitability",
        "PAYMENT_OVERDUE": "analyze_order_profitability",
        "orders/paid": "calculate_margin_recovery",
        "order.created": "calculate_margin_recovery",
        "shipping.subsidy_reconciled": "reconcile_shipping_subsidies",
    }
    for k, v in mapping.items():
        if event_type.lower().startswith(k.lower()):
            return v
    return "analyze_order_profitability"

def tiktok_api_get(endpoint: str, params: dict, tenant_ctx: dict) -> dict:
    """
    Perform authenticated GET request to TikTok API if access_token is present.
    """
    access_token = tenant_ctx.get("access_token")
    if not access_token:
        return {"error": "No access_token"}
    try:
        import httpx
        headers = {"Authorization": f"Bearer {access_token}"}
        url = f"https://open-api.tiktokglobalshop.com/{endpoint}?{urlencode(params)}"
        resp = httpx.get(url, headers=headers, timeout=10)
        return resp.json()
    except Exception as e:
        return {"error": str(e)}

# --- Main Action Executor ---

def execute_action(action: str, payload: dict, tenant_ctx: dict) -> dict:
    """
    Execute supported actions for TikTok Shop Margin Recovery Assistant.
    """
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a dict")
    action = action.lower()
    # Validate required fields for all actions
    required_fields = {
        "calculate_margin_recovery": ["order_id", "shipping_cost", "product_cost", "sale_price", "shipping_subsidy", "tax_rate"],
        "reconcile_shipping_subsidies": ["order_id", "shipping_cost", "shipping_subsidy"],
        "analyze_order_profitability": ["order_id", "shipping_cost", "product_cost", "sale_price", "shipping_subsidy", "tax_rate", "is_returned"],
    }
    if action not in required_fields:
        # Default: analyze_order_profitability
        action = "analyze_order_profitability"
    missing = [f for f in required_fields[action] if f not in payload]
    if missing:
        raise ValueError(f"Missing required fields: {missing}")

    # Convert fields to Decimal/bool as needed
    try:
        order_id = str(payload["order_id"])
        shipping_cost = to_decimal(payload["shipping_cost"])
        product_cost = to_decimal(payload.get("product_cost", 0))
        sale_price = to_decimal(payload.get("sale_price", 0))
        shipping_subsidy = to_decimal(payload.get("shipping_subsidy", 0))
        tax_rate = to_decimal(payload.get("tax_rate", 0))
        is_returned = bool(payload.get("is_returned", False))
    except Exception as e:
        raise ValueError(f"Invalid payload types: {e}")

    if action == "calculate_margin_recovery":
        breakdown = calculate_order_margin(
            sale_price, product_cost, shipping_cost, shipping_subsidy, tax_rate
        )
        return {
            "order_id": order_id,
            "action": action,
            "breakdown": breakdown,
            "status": breakdown["status"]
        }
    elif action == "reconcile_shipping_subsidies":
        # For demonstration, expected subsidy is 1/3 of shipping cost
        expected_subsidy = round_money(shipping_cost * Decimal('0.33'))
        result = reconcile_shipping_subsidies(shipping_cost, shipping_subsidy, expected_subsidy)
        return {
            "order_id": order_id,
            "action": action,
            "reconciliation": result,
            "status": result["status"]
        }
    elif action == "analyze_order_profitability":
        result = analyze_order_profitability(
            sale_price, product_cost, shipping_cost, shipping_subsidy, tax_rate, is_returned
        )
        return {
            "order_id": order_id,
            "action": action,
            "analysis": result,
            "status": result["status"]
        }
    else:
        # Should not reach here due to earlier normalization
        raise ValueError(f"Unknown action: {action}")

# --- Webhook Handler ---

def handle_webhook(event_type: str, payload: dict, tenant_ctx: dict) -> dict:
    """
    Handle TikTok webhook events, classify and process accordingly.
    """
    action = classify_tiktok_event(event_type)
    try:
        result = execute_action(action, payload, tenant_ctx)
    except Exception as e:
        return {
            "handled": False,
            "event_type": event_type,
            "error": str(e)
        }
    return {
        "handled": True,
        "event_type": event_type,
        "action": action,
        "result": result
    }