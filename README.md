# clawhunt-2514-wecom-crm-mapping

企业微信外部联系人与 CRM 联系人的映射方案**草案**：设计文档 + DDL 草案 + 回调时序图 + 20 个虚构映射用例，并把这三样东西都做成了**可被脚本断言**的结构化数据。

> 这是设计交付单，不是同步服务实现。仓库里没有任何连接真实企业微信或 CRM 的代码，也没有任何真实数据；`crm_contact` 是桩表，`CrmContact` 是值对象。

## 1 这个仓库解决什么问题

一份「设计文档」如果只有文字，验收只能靠人读；本仓库把验收标准里的每一条都变成了一条能跑的断言：

| 验收标准 | 断言在哪 | 证据文件 |
| --- | --- | --- |
| 设计文档包含表结构草案、3 级匹配规则、4 种回调处理、数据最小化与保留期限 | `tests/test_doc_sections.py` → `mapping/doccheck.py` 解析 markdown，断言四个章节存在、锚点齐全、正文有实质长度 | `docs/checks/ac1-sections.log` |
| 20 个虚构用例覆盖全部 5 种 match_status，每个用例都有期望动作 | `tests/test_cases.py` → `mapping/cases.py` 逐条**真跑**规则与状态机 | `docs/checks/ac2-cases.log` |
| 除 unionid 精确命中外不自动合并，所有建议需员工确认 | 三重断言：文档措辞、`rules.py` 只有 L1 能返回 confirmed、真 PostgreSQL 上 CHECK 约束拒绝无指向的 confirmed | `docs/checks/ac3-no-auto-merge.log`、`docs/checks/ac3-ddverify.log` |

## 2 目录结构

```
docs/
  mapping-design.md             主设计文档（8 节，含结论先行与未覆盖项）
  ddl/wecom_external_contact.sql   DDL 草案，PostgreSQL 16，可直接执行
  ddl/schema.md                 字段/约束/索引逐项说明
  callbacks.md                  4 种回调处理 + 4 张 mermaid 时序图
  data-minimization.md          存储/不存储字段、保留期限、员工离职继承
  checks/                       机器可读证据日志（本仓库的验收凭据）
mapping/
  rules.py                      三级匹配规则，纯函数
  status.py                     match_status 状态机与禁止迁移
  cases.py                      20 条用例的加载与执行器
  doccheck.py                   AC1/AC3 的文档断言
  ddl_verify.py                 在真 PostgreSQL 上执行 DDL 并逐条探测约束
cases/
  mapping_cases.json            20 条用例（机器可读，AC2 直接断言）
  cases_table.md                同一份用例的表格视图（人读）
tests/                          81 条测试（含 8 条配置与日志掩码的回归测试）
tools/
  run_checks.py                 重新生成 docs/checks/ 下全部日志与 cases_table.md
```

## 3 运行环境

| 依赖 | 版本 | 必需？ |
| --- | --- | --- |
| Python | 3.11 或更高 | 是 |
| pytest | 8.3.4 | 是（跑测试） |
| PostgreSQL | 16.x | 只有 DDL 那 7 条测试需要；没有服务器时它们 skip 并写明原因 |
| psycopg | 3.2.x | 同上 |

不需要 Redis、不需要 node、不需要任何第三方云服务。**配置只从环境变量读取**：`mapping/envfile.py` 是唯一的配置入口，先读进程环境变量，没有再读仓库根一个被 git 忽略的 `.env`，两者都没有就明确报错说明怎么配——不接受命令行参数传连接串，因为它会留在命令历史里。

```
python -m pip install -r requirements.txt
```

预期输出末行：`Successfully installed psycopg-3.2.3 pytest-8.3.4`（已装过则为 `Requirement already satisfied`）。

## 4 跑测试

### 4.1 不带数据库（跳过 DDL 那 7 条）

```
python -m pytest tests -q
```

预期输出：

```
74 passed, 7 skipped in 0.30s
```

### 4.2 带数据库（全部 81 条）

起一个一次性 PostgreSQL 16（端口自选，不要占用已有实例），把地址交给测试。两条路，都不写进命令历史：

**第一条（推荐）：环境变量**，在运行测试的进程环境里设 `WC_PG_DSN`，不落任何文件。

**第二条：仓库根的 `.env`**，已被 `.gitignore` 排除。格式与 `.env.example` 相同：

```
cp .env.example .env      # 然后把 host/port/user/dbname 换成自己的
```

`.env` 由 `mapping/envfile.py` 解析（只认 `WC_PG_DSN` 一个键、支持 `#` 注释与引号、拒绝把内容写回进程环境）。配好后直接跑：

```
python -m pytest tests -q
```

预期输出：

```
81 passed in 0.83s
```

两者都没配时，`mapping.ddl_verify.available()` 返回 False，那 7 条测试以明确理由 skip 而不是伪装通过，日志里那行 `result=SKIPPED` 会写清楚是「没配」还是「配了但服务器没应答」。**日志与断言消息里的连接串一律掩码**（`host=<redacted>`，只留 `dbname`），`tests/test_env_config.py` 里有一条测试对 `docs/checks/*.log` 全文扫 `postgresql://` 与 `secret=`，命中即失败。

### 4.3 重新生成证据日志

```
python tools/run_checks.py
```

预期输出（节选）：

```
columns_ok=True count=17
indexes_ok=True count=7
check=confirmed without crm_contact_id is rejected ok=True expected_state=23514 actual_state=23514
confirmed_without_crm=0
result=PASS
```

## 5 单独执行 DDL 草案

```
psql -h <本机> -p <端口> -U <用户> -d <库> -v ON_ERROR_STOP=1 -f docs/ddl/wecom_external_contact.sql
```

预期输出末行 `COMMIT`。脚本自带 `BEGIN`/`COMMIT`，重复执行幂等。

## 6 20 个用例一览

完整表格见 [`cases/cases_table.md`](cases/cases_table.md)，机器可读版本见 [`cases/mapping_cases.json`](cases/mapping_cases.json)。

| 期望状态 | 条数 | 用例编号 |
| --- | --- | --- |
| `confirmed` | 5 | C01 C02 C03 C04 C05 |
| `suggested` | 8 | C06 C07 C08 C09 C10 C11 C12 C13 |
| `conflict` | 3 | C14 C15 C16 |
| `unmatched` | 2 | C17 C18 |
| `ignored` | 2 | C19 C20 |

期望动作分布：`create_suggestion` 8、`auto_confirm` 5、`mark_conflict` 3、`noop` 2、`keep_ignored` 2。

## 7 与 S2-CRM / S3-MINI 的对接点

| 对接方 | 本仓库里是什么 | 对方就绪后换成什么 |
| --- | --- | --- |
| S2-CRM | `crm_contact` 桩表（只含本方案引用的 8 列）+ `mapping/rules.py` 里的 `CrmContact` 值对象 | 桩表换成 S2-CRM 的真实迁移；`CrmContact` 的来源换成 CRM 客户端 |
| S3-MINI | 只消费 `unionid` 一个字段，未绑定时为 `NULL`，L1 自然跳过 | 换成绑定查询接口，语义不变 |
| 企微服务端 | `docs/callbacks.md` 里的处理步骤与时序图，不含验签 | 真实回调网关在入口加验签后再进同一套处理骨架 |

## 8 数据

仓库内全部为虚构数据：联系人姓名（沈亦舟、李玮、苏晚棠等）、企业名（云启科技、海临文化、衡远实业等）、手机号（以 138 段开头的 11 位示例号）均为编造，与任何真实个人或企业无关。不含客户名称、账号、密钥或个人信息。

## 9 已知未覆盖

- 同步服务实现（回调网关、任务队列、CRM 写入客户端）不在本单范围。
- 企微回调验签未实现（依赖部署期的 `token`/`encodingAESKey` 配置）。
- 真实数据规模下的 L3 相似度性能未测（只有虚构数据）。
- `pgvector` 语义匹配未采用，第三级用的是需求指定的「企业名 + 姓名相似度」。
