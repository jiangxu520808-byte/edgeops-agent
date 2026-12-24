# EdgeOps 架构与时序

## 1　谁能看，谁能动

```mermaid
flowchart LR
  Mon[原监测系统] -->|心跳和状态| Web[本机运维台]
  Dev[Jetson] -->|只读采样| Obs[进程与双日志观察器]
  Obs --> Web
  Web -->|建立工单| DB[(SQLite)]
  Web -->|按工单发起诊断| AI[AgentArts]
  AI -->|HTTPS 工具调用| Gate[FastAPI 工具网关]
  Gate -->|核验身份与调用顺序| DB
  Gate -->|取证| Web
  Gate --> Book[本地手册]
  AI --> KB[云端知识库]
  Human[操作员] -->|批准具体计划| M[本机维护入口]
  M -->|单独核验身份和有效期| Dev
```

云端可读证据并提交候选诊断。维护入口使用独立权限，云端没有 SSH 凭证。上图为逻辑组件，网关和运维台可位于同一主机。本轮实机验收只使用诊断路径。

## 2　一次诊断如何完成

```mermaid
sequenceDiagram
  participant W as 运维台
  participant A as AgentArts
  participant G as 工具网关
  participant D as SQLite
  W->>D: 建单并分配 case_id
  W->>A: 发起本轮 invocation_id
  A->>G: 1 get_case
  A->>G: 2 get_device_status
  G->>D: 保留完整快照与工具轨迹
  G-->>A: 白名单状态字段
  A->>G: 3 read_service_logs
  A->>G: 4 search_runbook
  A->>G: 5 record_diagnosis
  G->>D: 保存候选诊断和引用
  A->>G: 6 get_case
  G-->>A: 回读本轮结果
  A-->>W: 返回回答与调用事件
  W->>D: 核对证据和回读后记录验收结果
```

本轮走过 5 个不同工具，首尾都读取工单。诊断缺少写回时，后续回读不能替代写回。核验失败时保留原始失败记录，重新评测使用新工单。

## 3　事实与手册怎样共同支撑回答

```mermaid
flowchart TD
  Q[用户问题] --> C[组件与排查目标]
  C --> L[检索本地手册]
  Q --> K[AgentArts 原生检索]
  L --> V[核对当次文档编号 版本 正文]
  K --> V
  F[设备与日志回执] --> T[核对设备 身份 时效]
  T --> B[事实与未知项]
  V --> H[有来源的处置建议]
  B --> R[复核回答及写入内容]
  H --> R
  R -->|一致| P[发布与回读]
  R -->|冲突| E[保留失败证据]
```

查询改写评测与正式库配置分开记录。手册用于解释排查方法，设备状态要有当次采样支持。同一份手册在两侧出现时按一个知识来源计。检索为空时不能补写虚构出处。

## 4　健康接口何时算恢复

```mermaid
flowchart TD
  A[独立健康样本] --> B{身份 连续性 时效合格}
  B -->|否| U[清空或重建窗口]
  B -->|是| C{连续两次未就绪}
  C -->|是| D[记录接口未就绪]
  C -->|否| E{连续两次就绪}
  D --> N[等待新样本]
  E -->|否| X[状态未知]
  E -->|是| F{窗口内有连续两次未就绪}
  F -->|是| G[健康接口恢复]
  F -->|否| H[健康接口就绪]
```

最多保留 12 个不同时间点。采样间隔大于 12 秒时重建窗口，重复样本不增加确认次数。接口恢复后还需要独立图像请求及业务结果复核，才能评价推理质量。
