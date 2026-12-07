import pytest
from handler import execute_action, handle_webhook

def test_calculate_margin_recovery_default_payload():
    payload = {
        "order_id": "123456789",
        "shipping_cost": 5.99,
        "product_cost": 29.99,
        "sale_price": 49.99,
        "shipping_subsidy": 2.0,
        "tax_rate": 0.08,
        "is_returned": False
    }
    tenant_ctx = {}
    result = execute_action("calculate_margin_recovery", payload, tenant_ctx)
    assert result["order_id"] == "123456789"
    assert result["action"] == "calculate_margin_recovery"
    breakdown = result["breakdown"]
    # Check numeric breakdowns (rounded to 2 decimals)
    assert round(breakdown["gross_revenue"], 2) == 49.99
    assert round(breakdown["product_cost"], 2) == 29.99
    assert round(breakdown["shipping_cost"], 2) == 5.99
    assert round(breakdown["shipping_subsidy"], 2) == 2.00
    assert round(breakdown["net_shipping_cost"], 2) == 3.99
    assert round(breakdown["commission"], 2) == round(49.99 * 0.05, 2)
    assert round(breakdown["affiliate_commission"], 2) == round(49.99 * 0.03, 2)
    assert round(breakdown["platform_fee"], 2) == round(49.99 * 0.02, 2)
    assert round(breakdown["taxes"], 2) == round(49.99 * 0.08, 2)
    # Total cost
    expected_total_cost = (
        29.99 + 3.99 +
        round(49.99 * 0.05, 2) +
        round(49.99 * 0.03, 2) +
        round(49.99 * 0.02, 2) +
        round(49.99 * 0.08, 2)
    )
    assert abs(breakdown["total_cost"] - round(expected_total_cost, 2)) < 0.01
    # Margin
    expected_margin = 49.99 - round(expected_total_cost, 2)
    assert abs(breakdown["margin"] - round(expected_margin, 2)) < 0.01
    # Margin pct
    expected_margin_pct = round(expected_margin / 49.99 * 100, 2)
    assert abs(breakdown["margin_pct"] - expected_margin_pct) < 0.01
    # Status
    assert breakdown["status"] in ("ok", "low_margin_alert")
    assert breakdown["currency"] == "USD"

def test_reconcile_shipping_subsidies_and_analyze_order_profitability_edge_cases():
    # Edge case: high shipping subsidy, low shipping cost
    payload_subsidy = {
        "order_id": "B2B-EDGE-1",
        "shipping_cost": 3.00,
        "shipping_subsidy": 2.99
    }
    tenant_ctx = {}
    result = execute_action("reconcile_shipping_subsidies", payload_subsidy, tenant_ctx)
    assert result["order_id"] == "B2B-EDGE-1"
    assert result["action"] == "reconcile_shipping_subsidies"
    reconciliation = result["reconciliation"]
    # Expected subsidy is 0.99 (rounded from 3.00*0.33)
    assert abs(reconciliation["expected_subsidy"] - 0.99) < 0.01
    assert abs(reconciliation["actual_subsidy"] - 2.99) < 0.01
    assert abs(reconciliation["discrepancy"] - (2.99 - 0.99)) < 0.01
    assert reconciliation["status"] == "discrepancy_found"

    # Edge case: negative margin due to high product cost, returned order
    payload_profit = {
        "order_id": "B2B-EDGE-2",
        "shipping_cost": 10.00,
        "product_cost": 100.00,
        "sale_price": 80.00,
        "shipping_subsidy": 5.00,
        "tax_rate": 0.10,
        "is_returned": True
    }
    result = execute_action("analyze_order_profitability", payload_profit, tenant_ctx)
    assert result["order_id"] == "B2B-EDGE-2"
    assert result["action"] == "analyze_order_profitability"
    analysis = result["analysis"]
    assert analysis["return_penalty"] == 10.0  # 10% of product_cost
    assert analysis["status"] == "returned_loss"
    assert analysis["margin"] < 0
    assert analysis["profitable"] is False
    assert analysis["cpa_floor"] == 12.0  # 15% of sale_price

def test_handle_webhook_successful_flow():
    # Simulate a TikTok webhook event for a paid order
    event_type = "orders/paid"
    payload = {
        "order_id": "TKTK-001",
        "shipping_cost": 7.50,
        "product_cost": 20.00,
        "sale_price": 50.00,
        "shipping_subsidy": 2.50,
        "tax_rate": 0.07,
        "is_returned": False
    }
    tenant_ctx = {}
    result = handle_webhook(event_type, payload, tenant_ctx)
    assert result["handled"] is True
    assert result["event_type"] == event_type
    assert result["action"] == "calculate_margin_recovery"
    assert "result" in result
    breakdown = result["result"]["breakdown"]
    assert breakdown["gross_revenue"] == 50.00
    assert breakdown["product_cost"] == 20.00
    assert breakdown["shipping_cost"] == 7.50
    assert breakdown["shipping_subsidy"] == 2.50
    assert breakdown["currency"] == "USD"
    assert breakdown["status"] in ("ok", "low_margin_alert")

def test_boundary_and_invalid_payloads():
    tenant_ctx = {}

    # Zero sale price, should not divide by zero
    payload_zero = {
        "order_id": "ZERO-ORDER",
        "shipping_cost": 0.0,
        "product_cost": 0.0,
        "sale_price": 0.0,
        "shipping_subsidy": 0.0,
        "tax_rate": 0.0,
        "is_returned": False
    }
    result = execute_action("calculate_margin_recovery", payload_zero, tenant_ctx)
    breakdown = result["breakdown"]
    assert breakdown["gross_revenue"] == 0.0
    assert breakdown["margin"] == 0.0
    assert breakdown["margin_pct"] == 0.0
    assert breakdown["status"] == "low_margin_alert"

    # Missing required field
    payload_missing = {
        "order_id": "MISS-1",
        "shipping_cost": 5.0,
        "product_cost": 10.0,
        "shipping_subsidy": 1.0,
        "tax_rate": 0.05,
        "is_returned": False
        # sale_price missing
    }
    with pytest.raises(ValueError) as excinfo:
        execute_action("calculate_margin_recovery", payload_missing, tenant_ctx)
    assert "Missing required fields" in str(excinfo.value)

    # Invalid types
    payload_invalid = {
        "order_id": "INV-1",
        "shipping_cost": "not_a_number",
        "product_cost": 10.0,
        "sale_price": 20.0,
        "shipping_subsidy": 1.0,
        "tax_rate": 0.05,
        "is_returned": False
    }
    with pytest.raises(ValueError) as excinfo:
        execute_action("calculate_margin_recovery", payload_invalid, tenant_ctx)
    assert "Invalid decimal value" in str(excinfo.value) or "Invalid payload types" in str(excinfo.value)

    # handle_webhook with missing fields
    event_type = "orders/paid"
    payload = {
        "order_id": "MISS-2",
        "shipping_cost": 5.0,
        "product_cost": 10.0,
        "shipping_subsidy": 1.0,
        "tax_rate": 0.05,
        "is_returned": False
        # sale_price missing
    }
    result = handle_webhook(event_type, payload, tenant_ctx)
    assert result["handled"] is False
    assert "Missing required fields" in result["error"]