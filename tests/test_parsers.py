import tempfile
import unittest
from pathlib import Path

from app.pipeline.parsers.alipay_parser import parse_alipay_statement
from app.pipeline.parsers.cmb_parser import _parse_pdf_text
from app.pipeline.parsers.wechat_parser import parse_wechat_statement
from openpyxl import Workbook


class ParserTests(unittest.TestCase):
    def test_parse_alipay_csv(self) -> None:
        content = "\n".join(
            [
                "交易号,交易创建时间,交易对方,商品名称,收/支,金额（元）",
                "2026001,2026-02-27 10:00:00,瑞幸咖啡,生椰拿铁,支出,25.60",
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "alipay.csv"
            path.write_text(content, encoding="utf-8")
            rows = parse_alipay_statement(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["external_id"], "2026001")
        self.assertEqual(rows[0]["amount"], -25.60)

    def test_parse_wechat_csv(self) -> None:
        content = "\n".join(
            [
                "交易时间,交易单号,交易对方,商品,收/支,金额(元),备注",
                "2026-02-27 10:00:00,wx0001,美团外卖,午饭,支出,18.80,工作日",
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "wechat.csv"
            path.write_text(content, encoding="utf-8")
            rows = parse_wechat_statement(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["external_id"], "wx0001")
        self.assertEqual(rows[0]["amount"], -18.80)

    def test_parse_wechat_xlsx(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "wechat.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.append(["微信支付账单明细"])
            ws.append(["交易时间", "交易类型", "交易对方", "商品", "收/支", "金额(元)", "支付方式", "当前状态", "交易单号", "商户单号", "备注"])
            ws.append(
                [
                    "2026-02-27 10:00:00",
                    "商户消费",
                    "美团外卖",
                    "午饭",
                    "支出",
                    "¥18.80",
                    "零钱",
                    "支付成功",
                    "wx0002",
                    "m0002",
                    "工作日",
                ]
            )
            wb.save(path)
            rows = parse_wechat_statement(path)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["external_id"], "wx0002")
        self.assertEqual(rows[0]["amount"], -18.80)

    def test_parse_cmb_pdf_text(self) -> None:
        text = "\n".join(
            [
                "2026-02-20 CNY -25.60 100.00 银联快捷支付 瑞幸咖啡",
                "2026-02-21 CNY -38.00 62.00 快捷支付 东莞金拱门食品有限公司",
            ]
        )
        rows = _parse_pdf_text(text)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["occurred_at"], "2026-02-20")
        self.assertEqual(rows[0]["amount"], -25.60)


if __name__ == "__main__":
    unittest.main()
