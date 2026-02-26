from enum import StrEnum


class Platform(StrEnum):
    ALIPAY = "alipay"
    WECHAT = "wechat"
    MEITUAN = "meituan"


class EmailType(StrEnum):
    ATTACHMENT = "attachment"
    PASSWORD = "password"
    OTHER = "other"
