import tempfile
import unittest
from pathlib import Path

from app.pipeline.parsers.alipay_parser import parse_alipay_statement
from app.pipeline.parsers.wechat_parser import parse_wechat_statement


class ParserTests(unittest.TestCase):
    def test_parse_alipay_csv(self) -> None:
        content = "\n".join(
            [
                "交易号,交易创建时间,交易对方,商品名称,金额（元）",
                "2026001,2026-02-27 10:00:00,瑞幸咖啡,生椰拿铁,25.60",
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "alipay.csv"
            path.write_text(content, encoding="utf-8")
            rows = parse_alipay_statement(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["external_id"], "2026001")
        self.assertEqual(rows[0]["amount"], 25.60)

    def test_parse_wechat_csv(self) -> None:
        content = "\n".join(
            [
                "交易时间,交易单号,交易对方,商品,金额(元),备注",
                "2026-02-27 10:00:00,wx0001,美团外卖,午饭,18.80,工作日",
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "wechat.csv"
            path.write_text(content, encoding="utf-8")
            rows = parse_wechat_statement(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["external_id"], "wx0001")
        self.assertEqual(rows[0]["amount"], 18.80)


if __name__ == "__main__":
    unittest.main()

