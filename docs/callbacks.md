# 回调处理与时序图

本节给出四种企业微信回调的处理步骤与时序图，以及一份共用的处理骨架。图用 mermaid 写，GitHub 直接渲染，不依赖图片。

## 共用骨架

四种回调都走同一个入口函数 `handle_callback(event)`：

```python
def handle_callback(event: dict) -> dict:
    """Entry point for every WeCom external-contact callback.

    Idempotent by construction: the row is looked up by the natural key first,
    so a repeated delivery of the same event converges instead of inserting a
    second row. Returns the disposition written to the audit log.
    """
    key = (event["org_id"], event["site_id"], event["external_userid"])
    row = repo.find_live(key)                     # partial unique index makes this unique
    handler = HANDLERS[event["change_type"]]      # add / del / edit / follow-append
    with uow.begin():                             # one transaction per callback
        disposition = handler(row, event)
        repo.touch_synced(row, event["occurred_at"])
    return disposition
```

三种分支都不会自己写 `match_status = "confirmed"`：只有 `_apply_match()` 在规则返回 `confirmed`（即 L1 unionid）时才直接确认，其余结果一律进待确认队列。

## 1 添加客户

回调：`change_external_contact`，`change_type = add_external_contact`。

处理步骤：

1. 按 `(org_id, site_id, external_userid)` 找存活行；找到则走「复活/补充」分支，找不到则插入新行（`match_status` 初值 `unmatched`）。
2. 用回调里的 `unionid` / `corp_name` / `remark` / `tag_ids` / `first_add_time` 补齐字段；`follow_userids` 首次写入为单元素数组。
3. 调 `rules.match()` 跑三级规则。
4. 按结果落状态：`confirmed` 直接确认并写 `crm_contact_id`；`suggested` 落建议并建一条待确认任务；`conflict` 建冲突任务；`unmatched` 进待人工认领列表。
5. 最后写 `last_synced_at`。

幂等点：`.5` 之前任何一步重复执行，结果相同；重复回调不会产生第二行（部分唯一索引 `uq_wecom_ext_live` 兜底），也不会把已确认的映射打回 `suggested`。

```mermaid
sequenceDiagram
    participant WX as 企业微信服务端
    participant GW as 回调网关
    participant MAP as 映射服务
    participant RULE as 规则引擎
    participant CRM as S2-CRM
    WX->>GW: change_external_contact(add_external_contact)
    GW->>MAP: handle_callback(event)
    MAP->>MAP: find_live(org, site, external_userid)
    alt 无存活行
        MAP->>MAP: INSERT 新行 status=unmatched
    else 已有存活行（重复投递）
        MAP->>MAP: 补字段，不新建行
    end
    MAP->>RULE: match(ext, crm_candidates)
    RULE-->>MAP: confirmed / suggested / conflict / unmatched
    alt confirmed（仅 unionid 命中）
        MAP->>CRM: 写跟进记录「新增外部联系人」
        MAP->>MAP: match_status=confirmed, crm_contact_id 落库
    else suggested / conflict
        MAP->>MAP: 建待确认任务，match_status 保持非 confirmed
    else unmatched
        MAP->>MAP: 进待人工认领列表
    end
    MAP-->>GW: disposition
```

## 2 删除客户

回调：`change_external_contact`，`change_type = del_external_contact`。

处理步骤：

1. 按自然键找存活行；找不到说明是重复投递或从未同步过，直接返回 `noop`。
2. `deleted_at = now()`、`match_status = "ignored"`。
3. **保留 `crm_contact_id` 历史**：不置空、不解绑，将来审计要能回答「这个人曾经对应哪个 CRM 联系人」。
4. **不删任何 CRM 跟进记录**。客户的跟进历史属于会员企业的销售资产，企微侧删好友不等于业务关系终止。
5. 写一条「客户删除」事件到审计日志。

幂等点：重复回调只把 `deleted_at` 更新为新的时间戳（或保持原值，按实现取先到者），状态与指向都不再变化。

```mermaid
sequenceDiagram
    participant WX as 企业微信服务端
    participant MAP as 映射服务
    participant CRM as S2-CRM
    WX->>MAP: change_external_contact(del_external_contact)
    MAP->>MAP: find_live(org, site, external_userid)
    alt 未找到存活行
        MAP-->>WX: noop（重复投递）
    else 找到
        MAP->>MAP: deleted_at=now(), match_status=ignored
        Note over MAP: 保留 crm_contact_id 不动
        MAP->>CRM: 不删除任何跟进记录
        MAP->>MAP: 审计日志「客户删除」
        MAP-->>WX: ignored
    end
```

## 3 编辑客户

回调：`change_external_contact`，`change_type = edit_external_contact`。

处理步骤：

1. 找存活行；找不到按「添加客户」流程补建（企微偶有乱序投递）。
2. 更新 `remark` / `tag_ids` / `corp_name`，**并重跑三级匹配**——备注改一个字就可能让手机号消失或出现，不重跑就会留着一个过期建议。
3. 结果映射：
   - 当前 `unmatched` 且新结果 `suggested` → 升级为 `suggested` 并建任务；
   - 当前 `suggested` 且新结果指向**另一个**联系人 → `conflict`（旧建议作废，不做隐式替换）；
   - 当前 `confirmed`：**只要 `unionid` 没变就不撤销**。备注改动、标签改动、企业名改动都不构成解除已确认映射的理由；若重跑出现第二个候选，降级为 `conflict` 但保留原 `crm_contact_id`，等员工裁决。
   - 当前 `ignored`：维持 `ignored`，不因编辑重新打扰员工。
4. 写 `last_synced_at`。

幂等点：以内容指纹（`remark` + `tag_ids` + `corp_name` 的哈希）与 `last_synced_at` 去重，内容未变的重复编辑回调不触发重跑。

```mermaid
sequenceDiagram
    participant WX as 企业微信服务端
    participant MAP as 映射服务
    participant RULE as 规则引擎
    participant EMP as 员工（工作台）
    WX->>MAP: change_external_contact(edit_external_contact)
    MAP->>MAP: find_live → 更新 remark/tag_ids/corp_name
    MAP->>RULE: match(ext, crm_candidates) 重跑
    RULE-->>MAP: 新结果
    alt 当前 confirmed 且 unionid 未变
        MAP->>MAP: 保持 confirmed（不撤销映射）
        opt 出现第二候选
            MAP->>EMP: 降级 conflict，请员工裁决
        end
    else 当前 suggested 且新结果指向另一人
        MAP->>EMP: conflict，旧建议作废
    else 当前 unmatched 且新结果 suggested
        MAP->>EMP: 升级 suggested，建待确认任务
    end
    MAP->>MAP: last_synced_at=now()
```

## 4 同一客户被多名员工添加

回调：`add_external_contact`，但 `(org_id, site_id, external_userid)` 已有存活行且是**另一个**员工触发的。

处理步骤：

1. 按自然键找到存活行（一定找得到，否则就是第 1 节的分支）。
2. `follow_userids` 追加新员工 userid 并去重（`array_append` + `array_position` 判存，或应用层 set 语义）。
3. **不新建行**：部分唯一索引 `uq_wecom_ext_live` 已经在库层堵死这条路。
4. 不重跑匹配（客户身份没变，重跑只会重复出同样的建议、重复打扰员工）。
5. 写一条「新增跟进员工」事件；**不再写「新增联系人」跟进记录**，避免 CRM 里同一个客户被记多笔添加。

幂等点：同一员工重复添加只会在数组里去重，长度不变。

```mermaid
sequenceDiagram
    participant WX as 企业微信服务端
    participant MAP as 映射服务
    participant DB as PostgreSQL
    participant CRM as S2-CRM
    WX->>MAP: add_external_contact（第二名员工）
    MAP->>DB: find_live(org, site, external_userid)
    DB-->>MAP: 已有行（follow_userids=[甲]）
    MAP->>DB: follow_userids 追加乙并去重 → [甲,乙]
    Note over DB: uq_wecom_ext_live 保证不出现第二行
    MAP->>CRM: 写「新增跟进员工」事件，不写新增联系人
    MAP-->>WX: noop（映射状态不变）
```

## 回调幂等性对照

| 回调 | 重复投递的后果 | 靠什么保证 |
| --- | --- | --- |
| 添加客户 | 不建第二行，状态不倒退 | `uq_wecom_ext_live` + 先查后写 |
| 删除客户 | `deleted_at` 幂等更新，映射与历史不变 | 自然键查存活行 |
| 编辑客户 | 内容指纹相同则不重跑 | 指纹 + `last_synced_at` |
| 多名员工添加 | 数组去重，长度不变 | `array_position` 判存 |
