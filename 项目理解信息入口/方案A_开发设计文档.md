# 方案 A 开发设计文档（含动态解压密码）

- 文档版本：v1.0
- 日期：2026-02-26
- 适用范围：个人账单聚合（支付宝 / 微信 / 美团）

## 1. 已确认决策

1. 推送渠道：邮件
2. 抓取频率：每周（配合每日轻量轮询防漏）
3. 存储位置：本机
4. 类目策略：规则优先 + LLM 兜底
5. 新增约束：支付宝/微信导出压缩包解压密码每次可能不同，需加入“密码录入与自动匹配”机制
6. 未来待办：Android RPA 专机（方案 B）暂不纳入本阶段

## 2. 目标与非目标

## 2.1 目标

1. 用户每周导出账单邮件后，系统自动收件、解压、解析、去重、分类、汇总并发送周报。
2. 对“每次不同解压密码”提供低打扰流程，保证可持续运行。
3. 解析链路可追踪、可重试、可审计。

## 2.2 非目标

1. 不实现平台官方 API 直连（个人账号不可行性高）。
2. 不实现 RPA 自动导出（后续方案 B）。
3. 不做多机分布式部署（先本机单实例）。

## 3. 端到端流程

1. 用户在支付宝/微信/美团导出账单压缩包，发送到项目邮箱。
2. 若压缩包有密码，用户再发送一封“密码邮件”到同一邮箱。
3. `EmailCollector` 拉取新邮件，保存原始邮件元数据与附件文件。
4. `PasswordIngestor` 解析密码邮件，入库加密密码记录。
5. `Decryptor` 自动匹配附件与密码并解压；失败则进入重试队列。
6. `Parser` 按平台解析账单，输出标准交易记录。
7. `Deduper` 执行去重入库。
8. `Classifier` 先规则分类，低置信度再调用 LLM。
9. 每周任务生成周报并通过邮件发送。

## 4. 密码录入设计（关键新增）

## 4.1 用户交互规范

密码邮件格式建议：

- 主题：`PWD|<platform>|<batch_id>`
- 正文：
  - `password=<解压密码>`
  - 可选 `file_sha256=<附件哈希>`
  - 可选 `note=<备注>`

平台枚举：`alipay` / `wechat`

示例：

```txt
Subject: PWD|wechat|2026W09

password=8k2F9X1p
file_sha256=7f4f4f...a1
```

## 4.2 匹配策略

附件与密码匹配优先级：

1. `file_sha256` 精确匹配
2. `batch_id + platform` 匹配
3. `platform + 时间窗（默认12小时）` 最近未解压附件

解压尝试策略：

1. 首次命中后立即尝试解压
2. 失败时保留错误码并退避重试（5m、30m、2h）
3. 超过 3 次失败转人工处理状态

## 4.3 安全要求

1. 密码仅加密存储（AES-GCM），密钥来自本机 Keychain 或 `.env` 中主密钥。
2. 日志严禁明文打印密码。
3. 密码记录默认 30 天后自动清理。
4. 解压后的原始文件默认保留 90 天，可配置。

## 5. 系统架构

模块划分：

1. `collector.email_collector`：IMAP 收件、邮件归档、附件落盘
2. `collector.password_ingestor`：密码邮件解析与存储
3. `pipeline.decryptor`：附件解压与密码匹配
4. `pipeline.parsers.*`：平台解析器（支付宝/微信/美团）
5. `pipeline.normalizer`：标准化字段映射
6. `pipeline.deduper`：去重策略
7. `pipeline.classifier`：规则分类 + LLM 兜底
8. `report.weekly_report`：周报聚合与 HTML 渲染
9. `notifier.email_sender`：SMTP 发报
10. `scheduler.jobs`：定时任务编排
11. `ops.reprocess`：失败任务重跑与运维命令

## 6. 项目结构建议

```txt
personal_assistant/
  app/
    collector/
    pipeline/
      parsers/
    report/
    notifier/
    scheduler/
    ops/
    db/
    models/
    main.py
  config/
    category_rules.yaml
  data/
    inbox_attachments/
    extracted/
    reports/
    logs/
  tests/
  .env.example
  requirements.txt
```

## 7. 数据库设计（SQLite）

## 7.1 `emails`

- `id` TEXT PK
- `message_id` TEXT UNIQUE
- `sender` TEXT
- `subject` TEXT
- `received_at` DATETIME
- `type` TEXT (`attachment` / `password` / `other`)
- `raw_path` TEXT
- `created_at` DATETIME

## 7.2 `attachments`

- `id` TEXT PK
- `email_id` TEXT FK
- `platform` TEXT
- `file_name` TEXT
- `file_path` TEXT
- `file_sha256` TEXT
- `encrypted` INTEGER
- `decrypt_status` TEXT (`pending` / `success` / `failed` / `manual_required`)
- `batch_id` TEXT NULL
- `occurred_week` TEXT NULL
- `created_at` DATETIME

## 7.3 `password_entries`

- `id` TEXT PK
- `email_id` TEXT FK
- `platform` TEXT
- `batch_id` TEXT NULL
- `file_sha256` TEXT NULL
- `password_ciphertext` TEXT
- `match_status` TEXT (`unused` / `matched` / `expired`)
- `expires_at` DATETIME
- `created_at` DATETIME

## 7.4 `transactions`

- `id` TEXT PK
- `platform` TEXT
- `external_id` TEXT
- `occurred_at` DATETIME
- `amount` NUMERIC
- `merchant` TEXT
- `item_desc` TEXT
- `category` TEXT
- `category_confidence` NUMERIC
- `source_attachment_id` TEXT FK
- `raw_payload` TEXT
- `created_at` DATETIME

唯一键：

- `UNIQUE(platform, external_id)`

补充索引（external_id 缺失容错）：

- `idx_txn_fallback(platform, occurred_at, amount, merchant)`

## 7.5 `job_runs`

- `id` TEXT PK
- `job_name` TEXT
- `started_at` DATETIME
- `finished_at` DATETIME
- `status` TEXT
- `summary` TEXT

## 8. 调度设计

1. 每日 10:00：`collect_emails_light`（防漏件，低成本）
2. 每周日 22:00：`weekly_parse_pipeline`（收件、解压、解析、分类、聚合）
3. 每周一 09:00：`send_weekly_report`
4. 每周一 09:30：`cleanup_expired_passwords`

时区统一为本机时区，配置项 `APP_TZ=Asia/Shanghai`（可改）。

## 9. 分类策略设计（规则 + LLM）

## 9.1 规则层

`config/category_rules.yaml`：

1. 精确商户映射（最高优先级）
2. 关键词映射（次优先级）
3. 金额阈值/时间段辅助规则（可选）

规则输出：

- `category`
- `confidence`（1.0 / 0.8 / 0.6）
- `reason`

## 9.2 LLM 兜底层

触发条件：

1. 规则无命中
2. 规则置信度 < 0.75

LLM 返回 JSON：

```json
{
  "category": "food_delivery",
  "confidence": 0.82,
  "reason": "merchant and item suggest meal order"
}
```

失败回退：

1. LLM 超时或错误时标记 `category=uncategorized`
2. 记录到 `classification_logs`（可选表）供后续规则迭代

## 10. 邮件周报设计

主题建议：

- `个人账单周报 - 2026W09`

正文结构（HTML）：

1. 本周总支出 + 上周环比
2. 平台分布（支付宝/微信/美团）
3. 类目 Top5
4. 异常消费提醒（单笔异常、类目突增）
5. 数据质量（解析失败数、待补密码数）

附件：

1. `weekly_summary.csv`
2. `weekly_details.csv`（可选）

## 11. 配置项（.env）

```dotenv
APP_TZ=Asia/Shanghai
DB_PATH=./data/app.db
ATTACHMENT_DIR=./data/inbox_attachments
EXTRACT_DIR=./data/extracted
REPORT_DIR=./data/reports

IMAP_HOST=imap.example.com
IMAP_PORT=993
IMAP_USER=your_project_mail@example.com
IMAP_PASS=your_imap_auth_code
IMAP_FOLDER=INBOX

SMTP_HOST=smtp.example.com
SMTP_PORT=465
SMTP_USER=your_project_mail@example.com
SMTP_PASS=your_smtp_auth_code
REPORT_TO=your_main_mail@example.com

LLM_PROVIDER=openai
LLM_API_KEY=xxx
LLM_MODEL=gpt-4.1-mini

CRYPTO_MASTER_KEY=base64_xxx
PASSWORD_RETENTION_DAYS=30
ATTACHMENT_RETENTION_DAYS=90
```

## 11.1 开发环境（Conda）

当前项目已创建本地 conda 环境（仅当前仓库使用）：

1. 环境路径：`/Users/weichong/Documents/working_area/personal_assistant/.conda/envs/personal_assistant`
2. Python 版本：`3.11`
3. 激活命令：

```bash
conda activate /Users/weichong/Documents/working_area/personal_assistant/.conda/envs/personal_assistant
```

4. 运行命令示例：

```bash
python -m app.main init-db
python -m app.main run-scheduler
```

5. 版本控制约束：`.conda/` 已写入项目 `.gitignore`，避免本地环境文件进入 Git。

## 12. 异常与可观测性

1. 任务日志按 `job_id` 贯穿。
2. 关键失败告警邮件触发条件：
   - 连续两周报发送失败
   - 待补密码附件 > 3
   - 解析失败率 > 20%
3. 所有异常保留错误分类码：`IMAP_ERR`、`UNZIP_BAD_PASSWORD`、`PARSER_SCHEMA_ERR`、`SMTP_ERR`。

## 13. 开发里程碑（建议）

## M1（3-4天）

1. 项目骨架、SQLite 建表、IMAP 收件、附件落盘
2. 密码邮件解析入库（加密存储）

## M2（4-5天）

1. 解压匹配引擎
2. 支付宝/微信 parser 接入
3. 去重入库

## M3（3-4天）

1. 美团 parser 接入
2. 规则分类 + LLM 兜底
3. 周报模板与 SMTP 发送

## M4（2-3天）

1. 重试/回填工具
2. 告警与清理任务
3. 集成测试与文档补全

## 14. 验收标准

1. 三平台样本账单均可成功入库。
2. 带密码压缩包在“密码邮件到达后”可自动解压。
3. 同一附件重复投递不重复入账。
4. 周报可按时发送且包含环比、类目、异常、质量信息。
5. 出错可追踪到邮件与附件级别，并可手工触发重跑。

## 15. 待办（方案 B 预留）

1. 新增 Android RPA 专机任务：自动导出触发、通知监听、准实时提醒。
2. 与方案 A 的接口约定：RPA 输出文件仍复用本方案附件入口与解析链路。
