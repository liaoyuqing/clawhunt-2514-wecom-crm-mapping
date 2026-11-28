# `wecom_external_contact` 字段说明

对应 DDL：[`wecom_external_contact.sql`](wecom_external_contact.sql)。目标库 PostgreSQL 16。

## 列定义

| # | 字段 | 类型 | 可空 | 默认 | 说明 |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `uuid` | 否 | `gen_random_uuid()` | 主键 |
| 2 | `org_id` | `uuid` | 否 | — | 组织隔离键，所有查询第一个条件 |
| 3 | `site_id` | `uuid` | 否 | — | 会员空间（站点）隔离键 |
| 4 | `external_userid` | `text` | 否 | — | 企微外部联系人 ID；`NOT NULL` 且非空白 |
| 5 | `unionid` | `varchar(64)` | 是 | `NULL` | 会员绑定小程序后才有；非空时必须 28 位 |
| 6 | `follow_userids` | `text[]` | 否 | `{}` | 添加了该客户的员工 userid；无 `NULL` 元素 |
| 7 | `corp_name` | `text` | 是 | `NULL` | 客户所在企业名 |
| 8 | `remark` | `text` | 是 | `NULL` | 员工备注，L2/L3 线索来源 |
| 9 | `tag_ids` | `bigint[]` | 否 | `{}` | 企微标签 ID |
| 10 | `first_add_time` | `timestamptz` | 是 | `NULL` | 首次添加时间 |
| 11 | `crm_contact_id` | `uuid` | 是 | `NULL` | 外键 → `crm_contact(id)`，`ON DELETE SET NULL` |
| 12 | `match_status` | `text` | 否 | `'unmatched'` | 5 值枚举，见下 |
| 13 | `last_synced_at` | `timestamptz` | 是 | `NULL` | 最后一次成功对账时间 |
| 14 | `created_at` | `timestamptz` | 否 | `now()` | 创建时间 |
| 15 | `created_by` | `uuid` | 是 | `NULL` | 创建人（企微回调写入时为 `NULL`） |
| 16 | `updated_at` | `timestamptz` | 否 | `now()` | 由触发器 `trg_wecom_touch_updated_at` 维护 |
| 17 | `deleted_at` | `timestamptz` | 是 | `NULL` | 软删除标记；非空即视为已删除 |

## `match_status` 取值

| 值 | 含义 | 是否要求 `crm_contact_id` 非空 |
| --- | --- | --- |
| `unmatched` | 未命中任何规则，或映射已解除 | 否 |
| `suggested` | 规则给出候选，待员工确认 | 否 |
| `confirmed` | 已确认映射 | **是**（`ck_wecom_confirmed_requires_crm`） |
| `conflict` | 命中多个不同候选，待员工二选一 | 否 |
| `ignored` | 员工拒绝，或客户已删除 | 否 |

## 约束与索引

| 名称 | 类型 | 定义 | 用途 |
| --- | --- | --- | --- |
| `wecom_external_contact_pkey` | 主键 | `(id)` | — |
| `ck_wecom_match_status` | CHECK | `match_status IN (5 值)` | 挡住拼错与未定义状态 |
| `ck_wecom_confirmed_requires_crm` | CHECK | `match_status <> 'confirmed' OR crm_contact_id IS NOT NULL` | **库层兜底「不自动合并」** |
| `ck_wecom_unionid_len` | CHECK | `unionid IS NULL OR length(unionid) = 28` | 挡住截断/异源 unionid |
| `ck_wecom_external_userid_not_blank` | CHECK | `length(btrim(external_userid)) > 0` | 挡住空串 |
| `ck_wecom_follow_userids_no_null` | CHECK | `array_position(follow_userids, NULL) IS NULL` | 挡住数组内 `NULL` |
| `fk_crm_contact` | 外键 | `crm_contact_id → crm_contact(id) ON DELETE SET NULL` | 挡住悬空指向；CRM 删除时自动降级 |
| `uq_wecom_ext_live` | 部分唯一索引 | `(org_id, site_id, external_userid) WHERE deleted_at IS NULL` | 同一活客户只有一行；软删后可重新添加 |
| `ix_wecom_ext_status` | 索引 | `(org_id, match_status) WHERE deleted_at IS NULL` | 待确认队列 |
| `ix_wecom_ext_unionid` | 索引 | `(org_id, unionid) WHERE unionid IS NOT NULL AND deleted_at IS NULL` | L1 查找 |
| `ix_wecom_ext_crm_contact` | 索引 | `(crm_contact_id) WHERE crm_contact_id IS NOT NULL` | CRM 侧反查 |
| `ix_wecom_ext_last_synced` | 索引 | `(org_id, last_synced_at)` | 增量对账扫描 |
| `ix_wecom_ext_follow_users` | GIN 索引 | `follow_userids` | 员工离职时批量找其名下客户 |

## 执行方式

```
psql -h <本机> -p <端口> -U <用户> -d <库> -v ON_ERROR_STOP=1 -f docs/ddl/wecom_external_contact.sql
```

预期输出末行：`COMMIT`。DDL 自带 `BEGIN` / `COMMIT`，整体成功或整体回滚；重复执行幂等（全部 `IF NOT EXISTS` / `CREATE OR REPLACE` / `DROP TRIGGER IF EXISTS`）。

`mapping/ddl_verify.py` 会在一个临时 schema 里跑这份 DDL 并逐条断言约束是否真的拦截（见 `tests/test_ddl_verify.py` 与 `docs/checks/ac3-ddverify.log`）。
