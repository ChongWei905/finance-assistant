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
6. 新增业务约束：招商银行账单作为更高覆盖率的主账本来源；支付宝/微信作为部分覆盖但备注更丰富的补充来源
7. 运行模式：采用“准实时异步处理”而非严格实时推送（当前邮箱侧无 IMAP IDLE）
8. 未来待办：Android RPA 专机（方案 B）暂不纳入本阶段

## 2. 目标与非目标

## 2.1 目标

1. 用户每周导出账单邮件后，系统自动收件、解压、解析、去重、分类、汇总并发送周报。
2. 对“每次不同解压密码”提供低打扰流程，保证可持续运行。
3. 解析链路可追踪、可重试、可审计。
4. 在招商银行 / 支付宝 / 微信存在重复交易时，输出“合并后的分析视图”，避免重复统计。
5. 系统重启后支持从上次游标继续增量处理，不重复遍历全部历史邮件。

## 2.2 非目标

1. 不实现平台官方 API 直连（个人账号不可行性高）。
2. 不实现 RPA 自动导出（后续方案 B）。
3. 不做多机分布式部署（先本机单实例）。
4. 本阶段不追求低置信度自动归并的完全准确，优先保证“可回溯 + 可重跑 + 不重复统计主报表”。
5. 不追求毫秒级实时收件，目标是秒级到分钟级准实时。

## 3. 端到端流程

1. 用户在支付宝/微信/美团导出账单压缩包，发送到项目邮箱。
   - 微信场景允许“下载通知邮件”形态：系统可从邮件正文提取下载链接并自动拉取 ZIP。
2. `MailWorker` 常驻轮询 IMAP（准实时），仅拉取游标之后的新邮件。
3. 若压缩包有密码，用户再发送一封“密码邮件”到同一邮箱。
4. `EmailCollector` 保存邮件元数据与附件，并更新邮件游标。
5. `PasswordIngestor` 解析密码邮件，入库加密密码记录。
6. `Decryptor` 自动匹配附件与密码并解压；失败则进入重试队列。
7. `Parser` 按平台解析账单，输出标准交易记录。
8. `Deduper` 执行去重入库。
9. `Merger` 执行跨来源重复识别与主从归并。
10. `Classifier` 先规则分类，低置信度再调用 LLM。
11. 每周任务生成周报并通过邮件发送。

## 3.1 多来源主从合并规则（新增）

### 来源角色

1. `cmb`（招商银行）：主账本来源，优先提供“是否发生过这笔消费”和金额口径。
2. `alipay` / `wechat`：补充来源，优先提供备注、商户描述、交易说明、分类线索。

### 最终分析口径

1. 周报、趋势、总支出统计以“合并后的主账本视图”为准。
2. 原始来源记录不删除，永远保留。
3. 若支付宝 / 微信记录无法匹配到招商银行记录，则保留为独立交易，避免漏计。

### 合并优先级

1. 优先保留招商银行的金额、记账日期、账户出入方向。
2. 优先补充支付宝 / 微信的备注、商户描述、用途说明、分类线索。
3. 当补充来源字段更具体时，允许覆盖主账本中的空值或低信息量字段。

## 4. 密码录入设计（关键新增）

## 4.1 用户交互规范

密码邮件格式建议：

- 主题：`PWD|<platform>` 或 `PWD|<platform>|<batch_id>`
- 正文：
  - `password=<解压密码>`
  - 可选 `note=<备注>`

平台支持别名（会自动归一化）：

1. `alipay` / `支付宝`
2. `wechat` / `微信` / `微信支付`
3. `cmb` / `招商` / `招商银行`

示例：

```txt
Subject: PWD|微信支付

password=8k2F9X1p
```

## 4.2 匹配策略

附件与密码匹配优先级：

1. 仅在同平台内匹配（`alipay`、`wechat`、`cmb` 各自隔离）。
2. 按“密码邮件时间与附件时间的绝对差值”从小到大排序。
3. 从最近密码开始尝试，失败则尝试下一条，直到全部失败。
4. `batch_id` 仅作为可选人工标记，不作为强依赖匹配键。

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
   - 包含微信下载通知邮件链接提取与账单文件下载
2. `collector.password_ingestor`：密码邮件解析与存储
3. `pipeline.decryptor`：附件解压与密码匹配
4. `pipeline.parsers.*`：平台解析器（支付宝/微信/美团/招商银行）
5. `pipeline.normalizer`：标准化字段映射
6. `pipeline.deduper`：去重策略
7. `pipeline.merger`：跨来源主从匹配与交易归并
8. `pipeline.classifier`：规则分类 + LLM 兜底
9. `report.weekly_report`：周报聚合与 HTML 渲染
10. `notifier.email_sender`：SMTP 发报
11. `scheduler.jobs`：定时任务编排
12. `runtime.mail_worker`：准实时收件轮询与任务分发
13. `runtime.cursor_store`：邮件游标持久化管理
14. `ops.reprocess`：失败任务重跑与运维命令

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

状态语义约定（运行时）：

1. `pending`：待解压或待匹配密码。
2. `success`：已成功解压并落到 `data/extracted`。
3. `failed`：本轮尝试失败，等待重试策略。
4. `manual_required`：达到重试上限，转人工处理。

建议后续补充字段：

1. `decrypt_attempts` INTEGER（默认 0）
2. `last_decrypt_at` DATETIME
3. `last_error_code` TEXT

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

新增说明：

1. `transactions` 保存“原始规范化交易”，不直接承担最终合并视图。
2. 招商银行接入后使用 `platform=cmb`。

## 7.5 `transaction_links`（新增）

- `id` TEXT PK
- `primary_transaction_id` TEXT FK
- `secondary_transaction_id` TEXT FK
- `link_type` TEXT (`duplicate` / `enrichment`)
- `confidence` NUMERIC
- `match_basis` TEXT
- `created_at` DATETIME

用途：

1. 记录“主记录”和“补充记录”的关联关系。
2. 保留匹配依据，支持后续重算与人工核查。

## 7.6 `canonical_transactions`（新增，实体事实表）

从当前版本开始，`canonical_transactions` 不再只是逻辑视图，而是“周报唯一事实表”。

建议字段（在现有字段上补充）：

- `id`
- `canonical_key`（UNIQUE，幂等键）
- `primary_transaction_id`
- `primary_platform`
- `amount`
- `occurred_at`
- `occurred_date`（`YYYY-MM-DD`）
- `merchant`
- `item_desc`
- `category`
- `source_summary`（JSON）
- `source_count`
- `merge_confidence`
- `created_at`
- `updated_at`

用途与约束：

1. 周报、趋势、类目统计只读取本表，不再直接读取 `transactions`。
2. 一笔 canonical 记录可由 1 条 `cmb` 主记录 + 0..N 条 `alipay/wechat` 补充记录构成。
3. 若无法匹配到 `cmb`，允许由单一来源记录直接落到 canonical。
4. 必须支持 UPSERT 幂等更新，防止重跑时重复入账。

## 7.7 `attachment_ingest_state`（新增）

用于记录“解压后的账单是否已导入 canonical”。

- `attachment_id` TEXT PK
- `platform` TEXT
- `file_sha256` TEXT
- `decrypt_status` TEXT
- `ingest_status` TEXT (`pending` / `success` / `failed`)
- `rows_created` INTEGER
- `rows_updated` INTEGER
- `error_code` TEXT
- `error_message` TEXT
- `ingested_at` DATETIME
- `updated_at` DATETIME

用途：

1. 防止同一附件反复导入。
2. 支持失败重跑与审计定位。
3. 作为“是否已经录入过”唯一依据。

## 7.8 `job_runs`

- `id` TEXT PK
- `job_name` TEXT
- `started_at` DATETIME
- `finished_at` DATETIME
- `status` TEXT
- `summary` TEXT

## 7.9 `sync_state`（新增）

- `key` TEXT PK
- `value` TEXT
- `updated_at` DATETIME

建议键：

1. `imap_last_uid`：已处理到的最新 UID（增量收件游标）
2. `imap_last_internaldate`：补充时间游标（可选）
3. `mail_worker_last_heartbeat`：Worker 心跳时间

## 8. 调度设计

1. 每日 10:00：`collect_emails_light`（防漏件，低成本）
2. 每周日 22:00：`weekly_parse_pipeline`（收件、解压、解析、分类、聚合）
3. 每周一 09:00：`send_weekly_report`
4. 每周一 09:30：`cleanup_expired_passwords`

时区统一为本机时区，配置项 `APP_TZ=Asia/Shanghai`（可改）。

## 8.1 准实时异步运行设计（新增）

### 基本原则

1. 收件处理由独立 `MailWorker` 执行，避免阻塞项目其他进程。
2. Worker 使用短周期轮询（建议 `15-60 秒`），实现准实时。
3. 每轮仅处理游标之后的新邮件，不做全量重复扫描。

### 任务流（异步）

1. `poll_new_mail`：读取 IMAP 新邮件 UID，写入本地队列。
2. `process_mail`：识别邮件类型（账单附件 / 密码 / 其他）。
3. `resolve_password`：密码邮件入库后，触发“待密码附件”重试任务。
4. `decrypt_attachment`：解压任务独立执行并更新状态。
5. `parse_attachment`：仅对解压成功附件解析原始交易。
6. `ingest_canonical`：将解析结果归并写入 `canonical_transactions`（UPSERT）。
7. `mark_attachment_ingested`：更新 `attachment_ingest_state` 为 `success/failed`。

### 重启恢复

1. 进程启动时先读取 `sync_state.imap_last_uid`。
2. 从该 UID 后续增量拉取邮件。
3. 未完成附件任务按状态自动恢复重试。
4. `attachment_ingest_state=success` 的附件默认跳过，不重复入 canonical。

### 并发控制

1. 单邮箱采集推荐 `单实例 worker` 防止游标竞争。
2. 解压与解析可使用有限并发（建议 2-4 workers）。
3. 若任务队列堆积，收件轮询仍继续，防止丢邮件。

## 8.2 主从匹配策略（新增）

第一阶段只做高置信度规则，避免误合并：

1. `金额一致`
2. `发生时间接近`（建议先用 `5-30 分钟` 时间窗，按来源逐步调参）
3. `交易方向一致`（支出 / 收入）
4. `商户或渠道线索相近`
5. `来源组合约束`：优先只做 `cmb <-> alipay`、`cmb <-> wechat`

匹配结果：

1. 高置信度：建立 `transaction_links`
2. 中低置信度：先不自动合并，仅记录候选结果
3. 无匹配：保留独立交易

## 8.3 字段合并策略（新增）

1. 金额：优先 `cmb`
2. 日期时间：优先 `cmb` 记账时间，补充来源保留原始发生时间
3. 商户名：优先更具体的一方
4. 备注 / `item_desc`：优先 `alipay` / `wechat`
5. 分类：基于合并后的商户与备注再分类
6. 原始来源列表：始终保留

## 8.4 周报读取口径（关键约束）

1. 周报查询层禁止直接汇总 `transactions.amount`。
2. 周报所有聚合（总额、环比、类目、Top 商户）统一读取 `canonical_transactions`。
3. `transactions` 与 `transaction_links` 仅用于审计、回溯和重建，不直接参与周报金额口径。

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
2. 平台分布（招商银行/支付宝/微信/美团）
3. 类目 Top5
4. 异常消费提醒（单笔异常、类目突增）
5. 数据质量（解析失败数、待补密码数）
6. 合并质量（成功归并数、未归并补充记录数、低置信度候选数）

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
MAIL_POLL_INTERVAL_SECONDS=30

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
   - 低置信度未处理的跨来源候选匹配持续累积
3. 所有异常保留错误分类码：`IMAP_ERR`、`UNZIP_BAD_PASSWORD`、`PARSER_SCHEMA_ERR`、`SMTP_ERR`。

## 13. 开发里程碑（建议）

## M1（3-4天）

1. 项目骨架、SQLite 建表、IMAP 收件、附件落盘
2. 密码邮件解析入库（加密存储）

## M2（4-5天）

1. 解压匹配引擎
2. 支付宝/微信 parser 接入
3. 招商银行 parser 接入（至少完成原始入库）
4. 去重入库
5. 邮件游标持久化（`imap_last_uid`）与增量拉取
6. canonical 实体事实表与 `attachment_ingest_state` 导入闭环

## M3（3-4天）

1. 美团 parser 接入
2. 招商银行 / 支付宝 / 微信跨来源归并
3. 规则分类 + LLM 兜底
4. 周报模板与 SMTP 发送

## M4（2-3天）

1. 重试/回填工具
2. 告警与清理任务
3. 常驻异步 `MailWorker` 与任务队列集成
4. 集成测试与文档补全

## 14. 验收标准

1. 支付宝 / 微信 / 招商银行样本账单均可成功入库。
2. 带密码压缩包在“密码邮件到达后”可自动解压。
3. 同一附件重复投递不重复入账。
4. 招商银行与支付宝 / 微信重复交易不会在主报表中被重复统计。
5. 周报可按时发送且包含环比、类目、异常、质量信息。
6. 出错可追踪到邮件与附件级别，并可手工触发重跑。
7. 系统重启后仅处理游标之后的新邮件，不重复全量历史扫描。
8. 收件轮询与解压解析任务异步执行，不阻塞主业务进程。

## 15. 待办（方案 B 预留）

1. 新增 Android RPA 专机任务：自动导出触发、通知监听、准实时提醒。
2. 与方案 A 的接口约定：RPA 输出文件仍复用本方案附件入口与解析链路。
