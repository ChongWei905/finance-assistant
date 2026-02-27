import unittest
from email.message import EmailMessage

from app.collector.email_collector import _extract_wechat_download_links, _filename_from_content_disposition


class WechatEmailLinkTests(unittest.TestCase):
    def test_extract_wechat_download_link(self) -> None:
        msg = EmailMessage()
        msg["Subject"] = "微信支付-账单流水文件"
        msg.set_content(
            "点击下载 https://tenpay.wechatpay.cn/userroll/userbilldownload/downloadfilefromemail?token=abc123"
        )
        links = _extract_wechat_download_links(msg)
        self.assertEqual(
            links,
            ["https://tenpay.wechatpay.cn/userroll/userbilldownload/downloadfilefromemail?token=abc123"],
        )

    def test_parse_filename_from_content_disposition(self) -> None:
        cd = (
            "attachment; filename*=UTF-8''%E5%BE%AE%E4%BF%A1%E8%B4%A6%E5%8D%95.zip; "
            'filename="%E5%BE%AE%E4%BF%A1%E8%B4%A6%E5%8D%95.zip"'
        )
        filename = _filename_from_content_disposition(cd)
        self.assertEqual(filename, "微信账单.zip")


if __name__ == "__main__":
    unittest.main()

