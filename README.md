# 沿廊市政·导向标牌引证

市政步行街艺术与导向标牌受道路用地和文化保护区条款约束。咨询员只能根据经审批公开的材料答复，修改后原会话需重新检查。

交接结果为附当前有效审批材料、条款和适用范围的引证答复。

## 本地运行

使用 Python 3.11.2。应用只依赖标准库，SQLite 以 WAL 模式保存状态。
在新数据文件上运行演示。命令接受 JSON 文件，也可使用 `-` 从标准输入读取。

```sh
python3 -m app walkthrough
python3 -m unittest
```

逐步执行同一流程时，使用一个新的 SQLite 文件。

```sh
export CATALOG_DB=data/example.sqlite3
python3 -m app seed
python3 -m app demo
python3 -m app --actor demo-viewer --role viewer search examples/query.json
python3 -m app --actor demo-viewer --role viewer search examples/dirty-query.json
python3 -m app operate examples/operation.json --key sample-operation
python3 -m app --actor demo-viewer --role viewer search examples/after-query.json
python3 -m app deltas --limit 4
```

正常样例首条结果为 `SG-51`。异常样例命令报告结构化输入错误。
可在已配置 pytest 的测试环境中运行 `pytest -q`。

## 业务流程

- 录入经审批签章的标牌材料。
- 按所在用地与保护覆盖层检索。
- 以材料段落逐字引证并记录版次。
- 再次追问需核验上一轮出处。
- 撤回错误材料并拒绝过期引证。

## 导向标牌备件单（净空尺寸与勘误）

咨询员用 `clearance` 加实测净空提问，一张备件单只引一条当前已批准的签章原文，申请人按单上指定的附件准备材料。

- **单位归一化**：`mm`、`cm`、`m` 与中文 `毫米/厘米/米`、`三厘米/三十厘米/三十一厘米/三米` 一律换算为整数毫米后**精确相等匹配**。`30 cm`、`300 mm`、`三十厘米` 同引三十厘米条款（300 mm）；`3 m` 是 3000 mm，绝不会被 `300 mm` 误引；实测 `31 cm` 只引三十一厘米条款。尺寸取自材料 `topics` 中的适用尺寸（也识别 `clearance/dimension` 等结构化字段）。
- **同日两份三十厘米签章材料**：工务卷 `GW-03` 第四版认可侧视图（`CLR-30CM-GW-V4`），测绘卷 `CH-05` 第五版认可现场照（`CLR-30CM-CH-V5`）。默认按“签章版次较新”选测绘卷第五版，单上附件为现场照；咨询员也可在开单请求中用 `source: {"id": "CLR-30CM-GW-V4"}` 显式指定工务卷第四版，此时单上要求的附件即为侧视图。单内 `available_sources` 列出本次尺寸下全部有效出处。
- **勘误与引文冻结**：备件单冻结所引签章正文的逐字文本与 SHA-256 指纹。勘误只改签章正文、沿用卷号/条款号/纸印版次时，新开的单引更正后的原话；拿勘误前的单追问（`GET/POST /v1/orders/<id>/recheck` 或 `order-recheck`）返回 `citation_invalidated` 与“原引文已失效”提示，且响应不含更正后的正文，不能用新话证明旧单。原文未动的其他材料所开单仍返回 `cited` 并追到原话。检索的 `previous` 锚点同样绑定正文指纹，同版次勘误也会判定失效。
- **并发与时限**：四个柜台各连开 12 张单、目录 1000 条材料时，聚合 48 个开单用时的第 95 百分位上限为 80 ms。实现上对已发布代次做校验快照缓存与尺寸/词项索引（单飞构建），写单使用每线程复用的短事务连接，SQLite WAL 下 `synchronous=NORMAL`。

内置叙事自检（临时库，含 1000 条材料的并发波与勘误全流程）：

```sh
python3 -m app scenario
```

对已播种场景数据的库开单（请求体见 `examples/order-30cm.json`、`examples/order-side-view.json`）：

```sh
export CATALOG_DB=data/scenario.sqlite3
python3 -m app --db "$CATALOG_DB" --role viewer --actor counter-1 order examples/order-30cm.json
python3 -m app --db "$CATALOG_DB" --role viewer --actor consultant-1 order examples/order-side-view.json
python3 -m app --db "$CATALOG_DB" --role viewer order-recheck SPO-XXXXXXXX
```

Python 领域层可直接使用 `app.domain.dimensions`（单位换算）与 `app.domain.orders`（`issue_order` / `recheck_order`），场景夹具在 `app/domain/scenario.py`。

## HTTP 服务

通过环境变量传入三枚不同、长度至少 24 位的 ASCII 令牌。
`viewer` 可查询和反馈，`editor` 可导入和预演，`publisher` 可发布、回滚和审计。
`CATALOG_DB` 指定本地 SQLite 文件。`CATALOG_PORT` 可覆盖 Compose 的宿主机端口。

```sh
export CATALOG_VIEWER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_EDITOR_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_PUBLISHER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
docker compose up --build -d
```

默认 Compose 端口为 19914，健康检查为 `/healthz`。本地可运行 `python3 -m app serve --seed`。
可用接口见 [HTTP 字段](docs/http.md)，同页列出上线与回滚规则。

## 目录结构

```text
app/                  Python 应用入口、命令和 HTTP 服务
  access.py           三角色授权与请求身份
  cli*.py             JSON 子命令、输入解析和错误退出
  http_api.py         ThreadingHTTPServer 与请求并发上限
  protocol.py         版本化 HTTP 路由及 JSON 请求边界
  db.py / schema.py   SQLite WAL 初始化、事务和表约束
  inventory.py        有序输入、软撤回与草稿快照
  postings.py         版本化倒排词项及增量更新
  releases.py         发布代次、校验与回滚
  release_checks.py   样例预演及校验签名
  search.py           请求读取固定代次并分发给领域引擎
  mutations.py        在同一事务内执行领域操作和重新发布
  feedback.py        曝光与反馈登记
  orders.py          备件单持久化与每线程写事务
  journal.py         幂等回执和审计事件
  scenario_run.py    净空备件单叙事自检（路由、选源、勘误、p95）
  domain/            本业务查询、写入规则与演示数据
    contracts.py    项目约定、演示数据和可用操作
    engine.py       在线检索、推荐或答案选择
    workflow.py     业务变更校验及生成记录变更
    citations.py     查询和写入共用的业务规则、引文指纹与锚点核验
    dimensions.py    mm/cm/m 与中文尺寸归一化和精确匹配
    orders.py        备件单开单、唯一出处选择、附件联动与勘误复核
    scenario.py      三十厘米双卷等叙事夹具与 1000 条目录构造
tests/               unittest 业务规则、并发、发布与端到端测试
examples/            正常查询、异常查询、备件单请求和上线操作 JSON
docs/                HTTP 合约和发布运行说明
Dockerfile           固定到 Python 3.11.2 的基础镜像
compose.yaml         API 服务和 SQLite 命名卷
requirements.txt     空依赖清单
pyproject.toml       工程元数据和可选 pytest 发现配置
```
