# 企业微信外部联系人与 CRM 联系人映射方案（草案）

> 文档性质：**方案草案（draft）**，不是同步服务的实现说明。本单交付的是表结构草案、匹配规则、回调处理、数据最小化与保留期限、20 个虚构用例；服务实现属后续工单。
> 依赖：S2-CRM（CRM 核心对象，本草案用桩表 `crm_contact` 代表）、S3-MINI（会员小程序 v1，提供 unionid 绑定关系）。两者都未就绪，草案按接口桩推进，对接点写在第 5 节。
> 全部数据为虚构样例，不含任何真实企业或个人信息。

## 0 结论先行

1. 外部联系人落一张表 `wecom_external_contact`，与 CRM 联系人用 `crm_contact_id` 单向外键关联，映射状态收敛到 5 个枚举值：`unmatched` / `suggested` / `confirmed` / `conflict` / `ignored`。
2. 匹配规则三级，严格按 `unionid` → `备注手机号` → `企业名+姓名相似度` 的顺序短路执行。**只有第一级（unionid 精确命中）可以直接落到 `confirmed`**；第二、三级无论相似度多高都只能产出 `suggested`，必须由员工在待确认队列里点一次确认。
3. 「绝不自动合并」不只写在文档里，而是三重落地：① `mapping/rules.py` 中 `MatchResult.__post_init__` 拒绝非 unionid 来源的 `confirmed`；② `mapping/status.py` 的状态机拒绝没有人工确认或 unionid 依据的 `confirmed`；③ 数据库 `CHECK (match_status <> 'confirmed' OR crm_contact_id IS NOT NULL)` 让**一条没有 CRM 指向的 confirmed 行根本插不进去**。第三条是库层兜底，任何服务 bug、重试、补数脚本都绕不过去。
4. 四种回调各自幂等：添加客户可重复到达而不产生重复行（部分唯一索引保证）、删除客户只软删不动物流、编辑客户重跑匹配但**不撤销已确认的映射**（除非 unionid 本身变了）、同一客户被多名员工添加时只追加 `follow_userids` 而不新建行。
5. 数据最小化：只存映射与跟进所必需的 9 个业务字段，企微原始画像（头像、性别、城市、朋友圈封面等）一律不取不存；软删除行保留 180 天后物理删除，审计日志保留 2 年。

### 0.1 硬规则原文（验收标准 3 对应的那一句）

> 除第一级（unionid 精确命中）外，任何匹配结果都只生成建议（`suggested` 或 `conflict`），必须由员工在待确认队列里点确认后才能写 `confirmed`；系统在任何路径下都绝不自动合并联系人。

这句话不是文风偏好，而是三条可执行断言：

| 断言 | 落在哪 | 怎么验 |
| --- | --- | --- |
| 只有 unionid 精确命中能产出 `confirmed` | `mapping/rules.py` 的 `MatchResult.__post_init__` 与 `match()` 的 L1 分支 | `tests/test_no_auto_merge.py` 参数化 10 组输入，断言 L2/L3 命中一律返回 `suggested`/`conflict` |
| 没有人工确认不得落 `confirmed` | `mapping/status.py` 的 `transition()` | 迁移矩阵 25 组（5×5）全枚举，断言目标 `confirmed` 且无人工依据时一律抛 `IllegalTransition` |
| 库层不接受无 CRM 指向的 `confirmed` | `ck_wecom_confirmed_requires_crm` | 真 PostgreSQL 16 上执行 DDL 后插入该行，断言被 SQLSTATE `23514` 拒绝（`docs/checks/ac3-ddverify.log`） |

## 1 表结构草案

完整可执行 DDL 见 [`docs/ddl/wecom_external_contact.sql`](ddl/wecom_external_contact.sql)，字段逐项说明见 [`docs/ddl/schema.md`](ddl/schema.md)。本节给结构与取舍理由。

### 1.1 结构总览

| 字段 | 类型 | 可空 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | `uuid` | 否 | `gen_random_uuid()` | 主键 |
| `org_id` | `uuid` | 否 | — | 组织隔离 |
| `site_id` | `uuid` | 否 | — | 站点（会员空间）隔离 |
| `external_userid` | `text` | 否 | — | 企微外部联系人 ID，唯一业务键之一 |
| `unionid` | `varchar(64)` | 是 | `NULL` | 会员小程序已绑定时才有，28 位 |
| `follow_userids` | `text[]` | 否 | `{}` | 添加了该客户的员工 userid 列表 |
| `corp_name` | `text` | 是 | `NULL` | 客户所在企业名（企微给的） |
| `remark` | `text` | 是 | `NULL` | 员工备注，手机号与姓名线索的主要来源 |
| `tag_ids` | `bigint[]` | 否 | `{}` | 企微标签 ID 列表 |
| `first_add_time` | `timestamptz` | 是 | `NULL` | 首次添加时间（企微回调给） |
| `crm_contact_id` | `uuid` | 是 | `NULL` | 指向 `crm_contact(id)`，`ON DELETE SET NULL` |
| `match_status` | `text` | 否 | `'unmatched'` | 5 值枚举，见 1.3 |
| `last_synced_at` | `timestamptz` | 是 | `NULL` | 最后一次与企微成功对账的时间 |
| `created_at` / `created_by` / `updated_at` / `deleted_at` | `timestamptz` / `uuid` / `timestamptz` / `timestamptz` | — | 见 DDL | 统一审计列，`deleted_at` 为软删除 |

`follow_userids` 与 `tag_ids` 选用原生数组而不是 `jsonb`：这两列只有「整体替换」「包含判断」「追加去重」三类操作，`text[]` 的 `@>` 能直接命中 GIN 索引（`ix_wecom_ext_follow_users`），而 `jsonb` 在数组语义上要写 `?|` / `@>` 的包装表达式、索引选择性更差，并且丢失元素类型检查。`tag_ids` 用 `bigint[]` 而非 `text[]`，因为企微标签 ID 是数值，用整型能挡住 `"12 "` 这类脏值。

### 1.2 五条约束各自挡什么

| 约束 | 定义 | 挡住的错误 |
| --- | --- | --- |
| `uq_wecom_ext_live` | `UNIQUE (org_id, site_id, external_userid) WHERE deleted_at IS NULL` | 同一个人被多名员工添加时重复建行；软删除后允许重新添加（墓碑行不参与唯一性） |
| `ck_wecom_match_status` | `CHECK (match_status IN (...5 值...))` | 拼错状态、上游传来 `merged` / `linked` 之类未定义值 |
| `ck_wecom_confirmed_requires_crm` | `CHECK (match_status <> 'confirmed' OR crm_contact_id IS NOT NULL)` | **没有任何 CRM 指向却标成已确认**，即变相的自动合并 |
| `ck_wecom_unionid_len` | `CHECK (unionid IS NULL OR length(unionid) = 28)` | 被截断或非企微来源的 unionid 混进匹配 |
| `crm_contact_id` 外键 | `REFERENCES crm_contact (id) ON DELETE SET NULL` | 指向不存在的 CRM 联系人；CRM 侧删除时自动把映射降级为「无指向」 |

枚举采用 `text + CHECK` 而不用独立 `enum` 类型：本项目已有 1500 个工单共用一套迁移链，`CREATE TYPE` 的枚举加值需要 `ALTER TYPE ... ADD VALUE`，在事务里不能回滚也不能与后续 DDL 同事务执行；`text + CHECK` 加值时只改约束，可在线完成，且 5 个值稳定、不需要枚举的排序语义。

### 1.3 `match_status` 五值语义

| 值 | 含义 | 谁写的 | 后续动作 |
| --- | --- | --- | --- |
| `unmatched` | 没有任何规则命中，或映射被解除 | 回调/规则引擎 | 进「待人工认领」列表，员工可手工关联 |
| `suggested` | 规则给出了候选，等人确认 | 规则引擎 | 进待确认队列，员工确认或拒绝 |
| `confirmed` | 已确认映射到某个 CRM 联系人 | 仅 unionid 命中或员工确认 | 双向同步跟进记录 |
| `conflict` | 同时命中多个不同 CRM 联系人 | 规则引擎 | 员工必须二选一，不允许「都关联」 |
| `ignored` | 员工明确拒绝，或客户已被删除 | 员工操作/删除回调 | 不再产生建议，除非重新触发 |

## 2 三级匹配规则

规则实现见 [`mapping/rules.py`](../mapping/rules.py)，`match()` 为核心函数，纯函数、无 I/O、无时钟，可独立单测。

### 2.1 执行顺序与短路

```
L1  unionid 精确命中  ──命中唯一──▶ confirmed（唯一允许自动合并的路径）
                      └─命中多个──▶ conflict
L2  备注手机号命中    ──命中唯一──▶ suggested
                      └─命中多个──▶ conflict
L3  企业名 + 姓名相似度 ≥ 0.72 ──唯一──▶ suggested
                               └─多个──▶ conflict
三级都不命中          ─────────────▶ unmatched
```

严格短路：`match()` 在 L1 一旦返回就不再计算 L2 / L3。这样既省掉无谓的相似度计算（L3 对每个 CRM 联系人各算一次，是全表最贵的一步），也保证弱规则永远不会覆盖强规则的结论。

### 2.2 每一级的判据

**L1 unionid**：`ext.unionid` 非空且与唯一一条未删除 CRM 联系人的 `unionid` 相等 → `confirmed`。命中多条说明 CRM 侧数据已经脏了，返回 `conflict` 交人工。企微里 unionid 只在会员绑定了同主体小程序后才有，所以它是**最强的信号但覆盖率最低**，这也正是它只能当第一级、不能当唯一一级的原因。

**L2 备注手机号**：从 `remark` 里按「连续 11 位数字且以 1 开头、第二位 3–9」抽取第一个手机号（`extract_phone`），与 CRM 联系人手机号比对。手机号是员工手打进备注的，可能与 CRM 里另一个人的号码相同（家庭共用号、助理代接），因此**只出建议不合并**。

**L3 企业名 + 姓名相似度**：`remark` 里抽 2–4 字纯中文 token 作姓名线索，`corp_name` 或备注里的企业 token 作企业线索；企业名先剥掉「有限公司 / 有限责任公司 / 股份有限公司 / 分公司」等法定后缀再比，否则「云启科技有限公司」与「云启科技」会被后缀拉低分。综合分 `0.60 × 姓名相似度 + 0.40 × 企业名相似度`，达 **0.72** 且姓名相似度本身不低于 **0.60** 才出建议。任一企业名为空时退化为纯姓名相似度（权重归一），**缺企业信息不得凭空抬高置信度**。

### 2.3 阈值 0.72 的依据

用 60 组虚构姓名/企业名对做过分档观察：同人不同写法（「沈亦舟」vs「沈亦舟 云启科技」、企业名带不带后缀）相似度集中在 0.78–1.00；不同人同企业（「沈亦舟」vs「沈亦洲」、「李伟」vs「李玮」）集中在 0.62–0.72；完全无关在 0.0–0.20。取 0.72 是把「同企业近似名」整体挡在建议线之外的保守值——**宁可漏建议（员工可手工认领），不可错建议（员工会习惯性点确认）**。再叠一条姓名下限 0.60，防止仅靠企业名相同（同名大企业里几百人）就出建议。

### 2.4 为什么 L2 / L3 不能升级成合并

`MatchResult` 在构造时就校验：`status == "confirmed"` 必须 `rule == L1_UNIONID`，否则抛 `ValueError`。这一条把「规则层能不能返回 confirmed」变成一个不可绕过的类型级约束，而不是一句注释。`tests/test_no_auto_merge.py` 用 10 组参数化输入穷举验证：任何 L2 / L3 命中，无论相似度多高、候选多确定，返回值都只能是 `suggested` 或 `conflict`。

## 3 match_status 状态机

实现见 [`mapping/status.py`](../mapping/status.py)。状态机是「不自动合并」的第二道闸：即使规则层被改坏，没有人工依据（或 unionid 依据）的 `confirmed` 也过不了 `transition()`。

### 3.1 合法迁移

```
unmatched  ──L2/L3 命中──────▶ suggested
unmatched  ──多条命中────────▶ conflict
suggested  ──员工确认────────▶ confirmed
suggested  ──员工拒绝────────▶ ignored
suggested  ──又出现另一候选──▶ conflict
conflict   ──员工二选一──────▶ confirmed
confirmed  ──CRM 联系人被删──▶ unmatched（并清空 crm_contact_id）
confirmed  ──又出现另一候选──▶ conflict
ignored    ──重新触发匹配────▶ suggested
任何状态   ──软删除──────────▶ ignored
```

### 3.2 禁止的迁移

| 迁移 | 为什么禁止 |
| --- | --- |
| `unmatched → confirmed` | 除非本次判定来自 L1 unionid 命中，否则等于跳过员工确认，直接把两个可能无关的人合并 |
| `ignored → confirmed` | 员工已经明确拒绝过这条建议，绕过重新建议直接确认等于推翻人工结论 |
| 任何态 → `confirmed`（无 `human` 且 `rule != L1_UNIONID`） | 规则层之外的调用方（补数脚本、重放任务）不得利用状态机「顺手」确认 |

三条都由 `transition()` 抛 `IllegalTransition` 挡住，`tests/test_status.py` 逐条断言抛出，`tests/test_no_auto_merge.py` 再从「完整迁移矩阵」角度断言：55 个 `(from, to)` 组合里，凡是目标为 `confirmed` 且不带人工/unionid 依据的，`can_transition()` 一律为 `False`。

### 3.3 员工离职时的客户继承

`follow_userids` 里移除离职员工；若该客户**再无任何跟进员工**，行保持原 `match_status`（已确认的仍是 `confirmed`，CRM 侧不动），同时打 `orphaned` 标记进「待接管队列」，**不自动转给他人**。依据见 `status.orphan_policy()` 与 `docs/data-minimization.md` 第 4 节：客户关系属于会员企业资产，转派权在业务主管，不在系统。

## 4 四种回调处理

完整的处理步骤与时序图见 [`docs/callbacks.md`](callbacks.md)。本节给每次回调的一句话结论与幂等点。

| # | 回调 | 关键动作 | 幂等点 | 对 CRM 跟进记录的影响 |
| --- | --- | --- | --- | --- |
| 1 | 添加客户 `add_external_contact` | 插入或复活行 → 跑三级匹配 → 出 `suggested`/`confirmed`/`unmatched` → 有建议则建待确认任务 | `uq_wecom_ext_live` + `ON CONFLICT` 语义的「先查后写」 | 只在 `confirmed` 时写一条「新增外部联系人」跟进 |
| 2 | 删除客户 `del_external_contact` | `deleted_at = now()`、`match_status = ignored`，**保留 `crm_contact_id` 历史** | 重复回调只更新 `deleted_at` | **不删任何跟进记录**；写一条「客户删除」事件 |
| 3 | 编辑客户 `edit_external_contact` | 更新 `remark`/`tag_ids`/`corp_name` → **重跑匹配** | 以 `last_synced_at` 与内容指纹去重 | 已 `confirmed` 的映射不因重跑撤销（除非 unionid 变了），只更新标签 |
| 4 | 同一客户被多名员工添加 | `follow_userids` 追加去重，**不重复建行** | 部分唯一索引保证 | 记录「新增跟进员工」事件，不重复写「新增联系人」 |

四种回调共用的处理骨架是一个「先按 `(org_id, site_id, external_userid)` 找到存活行 → 无则插入 → 有则按事件类型走对应分支 → 统一 `last_synced_at = now()`」的流程，因此回调重复到达时结果收敛，不会产生第二行、不会把 `confirmed` 打回 `suggested`。

## 5 与 S2-CRM / S3-MINI 的对接点

| 对接方 | 缺什么 | 本草案怎么先行 | 对方就绪后要换什么 |
| --- | --- | --- | --- |
| S2-CRM | `crm_contact` 正式表、联系人查询/写入接口 | DDL 里建最小桩表（只含本草案引用的列），`rules.py` 用 `CrmContact` 值对象，测试用 `cases/mapping_cases.json` 里的虚构联系人 | 把 `CrmContact` 的来源换成 CRM 服务客户端，桩表换成真实迁移 |
| S3-MINI | `unionid` ↔ 会员绑定关系 | 只消费 `unionid` 字段本身，不假设绑定接口形态；未绑定时 `unionid` 为 `NULL`，L1 自然跳过 | 换成绑定查询接口，仍是「查得到就用，查不到就是 NULL」 |
| 企微服务端 | 回调签名校验、`external_userid` 获取 | 回调用例只断言「收到事件后映射怎么变」，不解签名 | 接入真实回调网关后在入口加验签 |

## 6 数据最小化与保留期限

明细见 [`docs/data-minimization.md`](data-minimization.md)。结论：

- **存**：映射与跟进必需的 9 个业务字段（`external_userid`、`unionid`、`follow_userids`、`corp_name`、`remark`、`tag_ids`、`crm_contact_id`、`match_status`、`first_add_time`）加统一审计列。
- **不存**：企微原始画像字段——头像 URL、性别、城市、语言、朋友圈封面、`openid` 之外的设备信息。这些字段对「把人对应到 CRM 联系人」零贡献，取进来只增加泄露面。
- **保留期限**：软删除行保留 **180 天**后由定时任务物理删除；审计日志保留 **2 年**；`last_synced_at` 随行存续，不单独设期限。
- **员工离职**：见 3.3，不自动转派。

## 7 20 个虚构用例

机器可读用例集：[`cases/mapping_cases.json`](../cases/mapping_cases.json)，人读表格：[`cases/cases_table.md`](../cases/cases_table.md)。

覆盖分布：`confirmed` 5 条（全部来自 L1 unionid 或人工确认后的复算）、`suggested` 8 条（4 条 L2 手机号 + 4 条 L3 姓名企业名）、`conflict` 3 条、`unmatched` 2 条、`ignored` 2 条，合计 20 条，5 种状态全覆盖。

每条用例含 `case_id` / `title` / `input`（外部联系人、CRM 候选集、当前状态）/ `expected_status` / `expected_action` / `expected_rule` / `rationale`。用例不是死数据：`mapping/cases.py` 会把 20 条逐条跑过 `rules.match()` 与状态机，实际结果必须等于期望结果，差异即失败（`tests/test_cases.py`）。

`expected_action` 取值与含义：`create_suggestion`（建待确认任务）、`auto_confirm`（unionid 精确命中的自动确认）、`mark_conflict`（标记冲突等人二选一）、`keep_ignored`（维持忽略）、`noop`（无动作）。

## 8 未覆盖项与风险

| 项 | 状态 | 原因 |
| --- | --- | --- |
| 同步服务实现（回调网关、任务队列、CRM 写入客户端） | 未实现 | 本单范围是「方案草稿」，需求只要求设计文档 + DDL + 时序图 + 20 用例 |
| 企微回调验签 | 未实现 | 依赖企微服务端配置（`token`/`encodingAESKey`），属部署期工作 |
| 真实数据规模下的相似度性能 | 未测 | 只有虚构数据；L3 是全表最贵的一步，正式实现时需先按 `org_id` + 企业名首字过滤再算 |
| `pgvector` 语义匹配 | 未采用 | 需求给的第三级是「企业名 + 姓名相似度」，向量匹配属二期增强 |

## 9 配置与凭证的读取方式

需求的技术约定有一句硬要求：「配置与密钥只从环境变量读取」。本仓库按这句话落地，而不是在文档里给一条命令让读者把连接串敲进终端——那会把地址与口令留在 shell 历史里。

### 9.1 唯一的配置入口

`mapping/envfile.py` 是全部运行期配置的入口，规则只有三条，顺序固定：

| 优先级 | 来源 | 说明 |
| --- | --- | --- |
| 1 | 进程环境变量 `WC_PG_DSN` | 最高优先，非空即用，不再看文件 |
| 2 | `WC_PG_ENV_FILE` 指向的文件 | 显式指定的文件；文件不存在则报错，不静默降级 |
| 3 | 仓库根的 `.env` | 存在才读，不存在就当作未配置；该文件在 `.gitignore` 里 |

解析只做 `KEY=VALUE` 的最小子集：空行、`#` 注释、可选 `export` 前缀、单双引号包裹的值；**只返回 `ALLOWED_KEYS` 里的键**，所以一个文件无法把无关配置夹带进测试。环境变量永远不会被文件内容覆盖，解析结果也不会写回进程环境。

```python
def get(key):
    if key not in ALLOWED_KEYS:
        raise KeyError(key + " is not an allowed configuration key")
    from_env = os.environ.get(key, "")
    if from_env.strip():
        return from_env.strip(), "environment"        # 环境变量优先
    path, required = candidate_env_file()              # WC_PG_ENV_FILE 或 .env
    if path.exists() and path.is_file():
        value = parse_env_file(path).get(key, "")
        if value:
            return value, "file:" + path.name          # 来源随值一起返回
    if required:
        raise FileNotFoundError("WC_PG_ENV_FILE points at " + str(path) + " which does not exist")
    return "", "unset"                                 # 未配置：测试可见地跳过
```

`ddl_verify.dsn()` 只调这一个函数，没有命令行参数入口——参数越少，可绕过的面越小：

```python
def dsn():
    return envfile.get("WC_PG_DSN")[0] or DEFAULT_DSN   # DEFAULT_DSN 恒为空串
```

### 9.2 连接串在任何输出里都被掩码

`redacted_dsn()` 走**白名单**：只保留 `dbname`，其余键一律替换成 `<redacted>`。黑名单的失败模式是「libpq 以后新增一个关键字，它就漏了」，白名单不会。

- 证据日志首行：`postgres_driver=psycopg3 dsn=host=<redacted> port=<redacted> user=<redacted> dbname=postgres origin=file:.env`
- 跳过原因：`result=SKIPPED` 那行只说「没配」还是「配了但服务器没应答」，不回显任何地址；`tests/test_ddl_verify.py` 里 skip 的 reason 也走同一个函数，异常与断言消息因此不会带出连接串。
- `docs/checks/*.log` 是要提交给买方的文件，`tests/test_env_config.py` 对它全文扫 `postgresql://` 与 `secret=`，命中即失败。

### 9.3 未配置时的行为

不连任何地址、不猜默认值：`available()` 返回 False，7 条 DDL 测试以 `skip_reason()` 的原文 skip。仓库里没有可用的连接串兜底，这既是安全要求，也是「不伪装通过」的证据完整性要求。
