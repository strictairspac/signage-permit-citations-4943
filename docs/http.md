# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN 和 CATALOG_PUBLISHER_TOKEN，三个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/feedback | impression_id、item_id、event |
| GET | /v1/deltas | after、ceiling、limit，游标页只含变更元数据 |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation |
| POST | /v1/orders（别名 /v1/spare-orders、/v1/permits） | 备件单请求：`query`（含 `text` 与 `clearance` 实测尺寸）、可选 `source` 显式选定出处、可选 `counter` |
| GET | /v1/orders | 当前身份的备件单列表（publisher 可看全部），`limit` 默认 50 |
| GET | /v1/orders/<order_id> | 读取备件单及其冻结的签章原话、出处坐标与附件要求 |
| GET / POST | /v1/orders/<order_id>/recheck | 按当前已发布材料复核冻结引文；勘误失效返回 `citation_invalidated` |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |

备件单与净空规则：

- 查询文本或 `clearance` 字段中的尺寸统一换算为毫米后精确匹配：`30 cm`、`300 mm`、`三十厘米` 同为 300 mm；`3 m` 为 3000 mm，不会误配。
- 同一尺寸有多份同日有效签章材料时，默认引用纸印版次较新者（排序 `-revision`），响应含 `source`、`quotation`（开单时逐字冻结）、`quotation_digest` 与 `attachment`（申请人需准备的附件）；可用 `source: {"id": ...}` 在同尺寸命中集合内显式选择。
- 勘误沿用卷号、条款号和纸印版次、仅改签章正文时：新单引用更正文本；旧单 recheck 返回 `status=citation_invalidated`、`reason=signed_text_errata` 与中文 `message/notice`，响应不携带更正后的 `quotation`。原文未变的材料其单据仍返回 `status=cited` 与原话。
- 开单对 viewer/editor/publisher 开放（`orders` 权限）；POST recheck 可无请求体，也支持带 `{}` 的 POST。

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。

## 变更发布

导入采用按记录单调递增的序列号。同序列重放只允许内容完全相同。撤回使用 withdrawn=true。
把一页的 ceiling 和返回的 after 带到下一页，可以稳定遍历一次相同的草稿输入区间。

线上返回 generation、revision 和 snapshot，可复核实际使用的发布、策略和文档快照。
预览在同一事务上读取草稿输入和策略。发布可以比较 expected_high_water、expected_checksum 或 expected_preview_checksum。
同时指定 examples 和 require_match=true 时，发布要求每条业务样例命中预期首条结果。
发生写竞争时，先读当前发布，再由操作人决定是否重新提交。

回滚使用目标历史版本的成员范围，在里面使用现行记录和现行策略。已撤回的数据继续保持撤回。

可观察查询把命中结果挂到当时的 generation。回执只接受实际曝光的条目及同一身份，重复事件计一次。

如果导入草稿或回滚后的在线成员范围与输入不一致，业务操作返回版本冲突。发布员明确发布后，业务操作才会继续。
