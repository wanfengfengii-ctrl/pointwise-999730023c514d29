# 榕桥公益直播字幕校对台

社区互助站的导播把本地转录交给段务员，两台校对台处理已接字幕，播出员按编号领取冻结稿。接班人可以核对实际接段、仍在办的版本和段额往来。服务使用 Python 3.11 标准库、两台独立 SQLite 库和环回 JSON HTTP。

## 运行

- 完整正常回归 `python3 -B check_project.py`。该入口由运行平台随项目提供。
- 本地 unittest `python3 -B -m unittest discover`。
- 贯通演示 `python3 -B -m tests.test_demo`，启动两台真实环回服务，以 `examples/rongqiao.json` 为输入，检查切段、实领实用、原稿及交班。退出时回收服务和测试临时目录。

手工运行时可在项目目录的两个终端分别启动台站，数据库文件位于项目目录。

```sh
python3 -B -m session.runtime --role main --db main.sqlite --port 8801 --peer http://127.0.0.1:8802
python3 -B -m session.runtime --role secondary --db secondary.sqlite --port 8802 --peer http://127.0.0.1:8801
```

每台启动后输出绑定端口。打开场次的请求示例如下。

```sh
curl -sS -H 'Content-Type: application/json' --data '{"session_id":"live","main":"M","secondary":"S","main_credit":4,"secondary_credit":0,"rules":{"window_ms":900}}' http://127.0.0.1:8801/open
```

## 公开接口

操作用 `POST /操作名`，请求体为 UTF-8 JSON 对象，成功响应为 `{"ok":true,"result":...}`。业务拒绝为 `{"ok":false,"error":"错误码","message":"说明"}`。无效输入为 400，未知记录为 404，业务冲突为 409，持久写入失败为 500，需要对端才能完成的验稿在断联时为 503。收回和交班的待查是 HTTP 200 下 `state: "pending"` 的业务结果。请求体上限为 1 MiB。台间接口在本机受信任进程间使用。

| 操作 | 台站 | JSON 字段 | 结果 |
| --- | --- | --- | --- |
| `open` | 主 | `session_id, main, secondary, main_credit, secondary_credit, rules` | `policy` 和 `peer_sync` |
| `ingest` | 主 | `session_id, batch_id, transcript` | 该批 `segments` 和 `peer_sync` |
| `manifest` | 两台 | `session_id` | 本地已提交 `segments` |
| `grant` | 主 | `session_id, grant_id, amount` | `grant` 和 `peer_sync`，借单含原扣减后的 `available` |
| `claim` | 副 | `session_id, grant_id, claim_id, amount` | 正式领取号、数量 `amount` 和原领取后的 `available` |
| `recall` | 主 | `session_id, grant_id, recall_id` | 待查或已确认，含 `available`、`returned`，已确认时含 `closure` |
| `admit` | 两台 | `session_id, station_id, segment_id, admission_no` | `admission_id`、原接段号及首次接段后的 `available` |
| `status` | 两台或主 | `session_id`，主台可加 `grant_id` | 无借单号读取本台 `desk`，加借单号查询 `loan` 和两台 `desks` |
| `correct` | 两台 | `station_id, admission_id, text` | 正式校改 `version`、段号及正文 |
| `issue` | 主 | `session_id, release_id, segment_ids` | 正式播出稿及按序字幕 `lines` |
| `close` | 主 | `session_id, handover_id` | 待查或含实际工作、段额和冻结稿的正式交班 |
| `read` | 主 | `session_id, kind, record_id` | `kind` 为 `release` 或 `handover` 时返回冻结记录 |

`rules.window_ms` 为正整数。`rules.sentence_endings` 可省略，默认 `。！？.!?`。两台名称必须不同，开场额为非负整数。`transcript` 是含 `source_id, start_ms, end_ms, text` 的数组。时间为非负整数毫秒，允许零时长，拒绝布尔值和反向时间窗。先按开始时刻、结束时刻及输入顺序排序，用句末或整段跨度超窗切分。恰好等于时窗可合并。单条长句独立成段。每段原文按组内顺序连接，保留完整来源。空批返回空数组且不占批次号，已提交批次按原结果复领，新增批次不会重排旧段号。

`peer_sync` 为 `pending` 时，本台提交已经完成。恢复连接后可原号重投开场、收转录或借出，继续同步。转录重投同步本场完整清单。副台凭本地已有授权、素材和额度办理工作。主台借出立即扣额，副台实领立即增额。已耗额度仍算在该笔借单的累计实领中。关闭仅收回未领额，同场同笔借单使用一个收回号。若关闭回包失答，复用原收回号续办，待查间原有未借额度仍可使用。已成功首领复领优先于关闭检查，迟到的首次领取返回 `loan_closed`。同号异参返回 `request_conflict`。查单的 `returned` 只记录主台已确认归还，对端不可读时缺失的实时领取和副台工作信息使用 `null`。`outstanding` 是尚未结清的余量，实领不明时按全笔未结列示。

接段号按场、按台绑定到正式接段，同台同段以另一个号重投仍返回原接段并绑定该别名。校改在接段所在台提交，使用返回的整数 `admission_id`，每次有效提交推进一个版本。签发接受无重复的非空段号集合。同段两台均有校改时主台优先，使用选中台当前正式版本。稿行固定正文、台号、接段号、版本、毫秒边界和原句出处。校改推进、重开及其他发布请求均保留旧稿。

关场须先结清本场借单，即使借单已经领完也要办理正式收回。先前借单待查时两台可继续办日常工作。开始取得副台最终工作快照后，主台保留同一交班号续办并暂停新写，避免冻结快照之后再接段。同号 `close` 重投可取得冻结结果。交班对每条接段区分 `awaiting_revision`、`awaiting_release`、`published`，最后一种要求该台该接段的当前版本确实入稿。未接素材仍留在清单中。已签稿、正式交班及已成功的原号结果在关场后保持可读。
