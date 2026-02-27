import unittest

from app.pipeline.parsers.cmb_credit_parser import _parse_pages


class CmbCreditParserTests(unittest.TestCase):
    def test_parse_credit_pdf_lines(self) -> None:
        pages_text = [
            "\n".join(
                [
                    "招商银行信用卡对账单（个人消费卡账户 2025年04月）（补）",
                    "账单日 2025年04月22日",
                    "退款",
                    "03/23 03/24 支付宝-金拱门（中国）有限公司 -81.50 2370 -81.50(CN)",
                    "消费",
                    "03/24 03/25 滴滴支付-滴滴出行快车 29.31 2370 29.31(CN)",
                    "03/27 03/31 JetBrains Americas INC 989.67 6096 136.03(US)",
                ]
            )
        ]

        rows = _parse_pages(pages_text=pages_text, file_name="2025年04月信用卡账单.pdf")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["occurred_at"], "2025-03-24")
        self.assertEqual(rows[0]["amount"], 81.50)
        self.assertEqual(rows[1]["amount"], -29.31)
        self.assertEqual(rows[2]["amount"], -989.67)
        self.assertIn("支付宝", rows[0]["merchant"])
        self.assertTrue(str(rows[0]["external_id"]).startswith("cmbcc_"))


if __name__ == "__main__":
    unittest.main()
