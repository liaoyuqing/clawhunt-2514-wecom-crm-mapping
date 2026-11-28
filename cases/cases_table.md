# 20 个虚构映射用例

机器可读版本：[`../cases/mapping_cases.json`](../cases/mapping_cases.json)。本表由 `tools/render_cases_table.py` 从 JSON 生成，两者同源。

| # | 用例 | 输入要点 | 期望 match_status | 期望动作 | 命中规则 | 依据 |
| --- | --- | --- | --- | --- | --- | --- |
| C01 | unionid 精确命中，唯一候选 | unionid 已绑定；备注 “沈亦舟 云启科技”；当前 unmatched；CRM 候选 2 条 | `confirmed` | `auto_confirm` | L1_UNIONID | unionid 与会员小程序绑定的一致，是唯一允许自动合并的路径；L2 未参与计算，短路生效 |
| C02 | unionid 命中但员工从未确认过，仍自动确认 | unionid 已绑定；当前 unmatched；CRM 候选 1 条 | `confirmed` | `auto_confirm` | L1_UNIONID | unmatched 直接进 confirmed 的唯一合法情形：本次判定确实来自 L1 unionid，状态机放行 |
| C03 | 员工确认 L2 建议后落库 | 备注 “顾清和 13700000003”；当前 suggested；CRM 候选 1 条；员工已确认 crm-04 | `confirmed` | `auto_confirm` | L2_PHONE | 手机号只生成建议；本条的 confirmed 来自 employee_confirmed_as（人工确认），不是规则直接合并 |
| C04 | 已确认行收到重复的添加回调 | unionid 已绑定；当前 confirmed；CRM 候选 1 条 | `confirmed` | `auto_confirm` | L1_UNIONID | 幂等重放：回调重复到达不会产生第二行、不会改变指向 |
| C05 | 冲突中员工二选一后确认 | 备注 “梁书禾 13900000005”；当前 conflict；CRM 候选 2 条；员工已确认 crm-07 | `confirmed` | `auto_confirm` | L2_PHONE | 手机号命中两条候选 → conflict；员工二选一后才落 confirmed，系统不自选 |
| C06 | 备注手机号与 CRM 一致，唯一候选 | 备注 “沈亦舟 云启科技 13800000011”；当前 unmatched；CRM 候选 1 条 | `suggested` | `create_suggestion` | L2_PHONE | 手机号只是员工手打线索，可能共用号，只出建议 |
| C07 | 手机号在备注里带连字符分隔 | 备注 “138-0000-0012 李玮”；当前 unmatched；CRM 候选 1 条 | `suggested` | `create_suggestion` | L2_PHONE | 号码分隔符被归一化后仍能抽出 11 位号码，规则不因写法丢建议 |
| C08 | 手机号命中但姓名不符 | 备注 “联系人 13600000013”；当前 unmatched；CRM 候选 1 条 | `suggested` | `create_suggestion` | L2_PHONE | 手机号是雇员手写，姓名不符不影响出建议，但绝不自动合并；由员工判断是否同一人 |
| C09 | 手机号命中，且 L3 也会命中同一人 | 企业名 云启科技有限公司；备注 “周予安 云启科技 13700000014”；当前 unmatched；CRM 候选 1 条 | `suggested` | `create_suggestion` | L2_PHONE | L2 先命中即短路，不再计算 L3；规则来源记录为 L2，便于回溯是哪条规则给出的建议 |
| C10 | 无手机号，企业名与姓名相似度达阈值 | 企业名 云启科技有限公司；备注 “沈亦舟 云启科技”；当前 unmatched；CRM 候选 1 条 | `suggested` | `create_suggestion` | L3_NAME_CORP | 企业名剥掉有限公司后缀后完全一致、姓名一致，综合分 1.0 远超 0.72，仍只出建议 |
| C11 | 企业名带后缀差异仍命中 | 企业名 海临文化传播有限公司；备注 “李玮”；当前 unmatched；CRM 候选 1 条 | `suggested` | `create_suggestion` | L3_NAME_CORP | 后缀剥离让同一企业的两种写法收敛，避免因写法差异漏建议 |
| C12 | 企业名太泛，姓名相似但企业不同 | 企业名 衡远实业集团；备注 “苏晚棠”；当前 unmatched；CRM 候选 2 条 | `suggested` | `create_suggestion` | L3_NAME_CORP | 只有企业名高度一致的 crm-17 过线；近似名 crm-18 企业不同，综合分不足 0.72，不构成冲突 |
| C13 | 备注里的企业线索补位 | 备注 “顾清和 行知咨询 13700000015”；当前 unmatched；CRM 候选 2 条 | `suggested` | `create_suggestion` | L3_NAME_CORP | ext.corp_name 为空时用备注里的企业 token 补位；补的是企业线索，不是置信度 |
| C14 | unionid 在 CRM 侧重复，无法判定指向 | unionid 已绑定；当前 unmatched；CRM 候选 2 条 | `conflict` | `mark_conflict` | L1_UNIONID | 最强信号本身出现重复，说明 CRM 侧数据脏了；系统不猜，交人工二选一 |
| C15 | 手机号命中两条候选人 | 备注 “13700000016 李玮”；当前 unmatched；CRM 候选 2 条 | `conflict` | `mark_conflict` | L2_PHONE | 同一号码对应两条 CRM 联系人（家庭共用号/助理代接），必须人工区分 |
| C16 | 已确认行又出现第二个候选 | 备注 “周予安 13700000017”；当前 confirmed；CRM 候选 2 条 | `conflict` | `mark_conflict` | L2_PHONE | 已确认不等于锁死：编辑回调带来新候选时降级为 conflict，但不自行解绑也不自行改指向 |
| C17 | 三级都不命中 | 企业名 青梧供应链；备注 “陌生人 无号码”；当前 unmatched；CRM 候选 1 条 | `unmatched` | `noop` | — | 无 unionid、无号码、企业名与 CRM 有记录的都对不上，进待人工认领列表 |
| C18 | 命中候选已被软删除 | 备注 “沈亦舟 13800000019”；当前 unmatched；CRM 候选 1 条 | `unmatched` | `noop` | — | CRM 侧软删除的联系人不参与匹配，避免建议指向已离职/已清理的资料 |
| C19 | 员工已拒绝，匹配再次命中仍维持忽略 | 备注 “沈亦舟 13800000020”；当前 ignored；CRM 候选 1 条 | `ignored` | `keep_ignored` | L2_PHONE | 人工拒绝是终态优先：规则仍会命中，但结果被 ignored 抑制，不重复打扰员工 |
| C20 | 客户被删除后收到删除回调 | 当前 ignored；CRM 候选 1 条 | `ignored` | `keep_ignored` | — | 删除回调只软删、保留 crm_contact_id 历史、不删 CRM 跟进记录；重复到达不再变化 |

覆盖统计：confirmed 5 条、suggested 8 条、conflict 3 条、unmatched 2 条、ignored 2 条。
