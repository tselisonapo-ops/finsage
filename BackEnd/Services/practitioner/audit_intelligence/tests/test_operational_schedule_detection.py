"""Regression tests for content-based operational schedule detection."""
import unittest

from BackEnd.Services.practitioner.audit_intelligence.business_profile import (
    _parse_sales_schedule, collect_operational_datasets,
)


class TestOperationalScheduleDetection(unittest.TestCase):
    def test_sales_schedule_is_detected_from_columns_not_sheet_title(self):
        rows = [
            ["Apex Engineering Contractors", "FY2026"],
            ["Revenue analysis / project billing"],
            ["Description", "Quantity", "Sales Value"],
            ["Project A", 10, 15000],
            ["Project B", 5, 9000],
            ["Total", 15, 24000],
        ]
        parsed = _parse_sales_schedule(rows)
        self.assertTrue(parsed["has_qty_column"])
        self.assertEqual(parsed["units"], 15)
        self.assertEqual(parsed["revenue"], 24000)
        self.assertTrue(parsed["has_sales_context"])
        boq = _parse_sales_schedule([
            ["Bill of quantities"],
            ["Item", "Quantity", "Amount"],
            ["Concrete", 10, 15000],
        ])
        self.assertFalse(boq["has_sales_context"])

    def test_sales_schedules_are_aggregated_and_provenance_is_retained(self):
        def doc(name, sheet, qty, amount):
            return {
                "file_name": name,
                "data_json": {"schedules": {"other": [{
                    "sheet": sheet,
                    "rows": [
                        ["Billing export"],
                        ["Service", "Qty", "Amount LSL"],
                        ["Works", qty, amount],
                        ["Total", qty, amount],
                    ],
                }]}},
            }

        datasets = collect_operational_datasets(
            {}, {}, [
                doc("billing_a.xlsx", "Revenue Analysis", 10, 15000),
                doc("billing_b.xlsx", "Dispatch Summary", 5, 9000),
            ])
        self.assertEqual(datasets["units_sold"]["value"]["units"], 15)
        self.assertEqual(datasets["avg_selling_price"]["value"]["implied"], 1600)
        self.assertEqual(len(datasets["units_sold"]["provenance"]), 2)


if __name__ == "__main__":
    unittest.main()
