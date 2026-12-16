# HTTP 调用

后端地址默认 `http://127.0.0.1:9007`，可用 `RETRO_T5_URL` 覆盖。使用现有服务，不在调用 skill 时另加载一份模型。

```bash
retro_url="${RETRO_T5_URL:-http://127.0.0.1:9007}"
curl --fail-with-body --silent --show-error --max-time 10 "$retro_url/health"
curl --fail-with-body --silent --show-error --max-time 180 \
  "$retro_url/api/predict" -H 'Content-Type: application/json' \
  --data '{"input_smile":"CCOC(C)=O","beam_size":5}'
```

若本机服务请求被环境中的 HTTP 代理转发，为 curl 设置 `NO_PROXY=127.0.0.1,localhost,::1`，或对本机请求加 `--noproxy '*'`。

单步预测可传 `Reaction_type`（注意大小写），如 `<RX_5>`；省略时用后端默认值。`request_id` 为 1–64 位字母、数字、下划线或连字符。可调用 `POST /api/cancel`，请求体 `{"request_id":"之前提交的ID"}` 取消。使用 `/api/predict` 获取去重候选；旧的 `POST /` 会重复最后一项补齐数量。

提交规划后保存返回的 UUID：

```bash
curl --fail-with-body --silent --show-error --max-time 30 \
  "$retro_url/api/plans" -H 'Content-Type: application/json' \
  --data '{"target":"CCOC(C)=O","inventory":["CCO","CC(=O)O"],"strategy":"search","max_depth":3}'
```

| 操作 | 方法与路径 | JSON 请求体 |
| --- | --- | --- |
| 查询任务 | `GET /api/plans/{id}` | 无 |
| 取消任务 | `POST /api/plans/{id}/cancel` | `{}` |
| 继续开放叶子 | `POST /api/plans/{id}/continue` | `{"leaf":"SMILES","steps":["步骤ID"]}` |
| 分子信息 | `POST /api/molecules` | `{"smiles":["CCO","CC(=O)O"]}` |

`max_depth` 为 1–8，库存和分子信息最多 500 项。`agent` 策略需要后端配置 LLM。继续操作中的 `leaf`、`steps` 必须来自最新查询结果的同一条路线；省略 `steps` 选择首条匹配路线，空数组只匹配无步骤路线。

HTTP 400 为输入错误，404 为任务不存在，409 为状态或请求 ID 冲突，499 为预测已取消，503 为队列满。不要将错误 JSON 当作预测结果。规划运行时限由后端 `planner.timeout_seconds` 控制，默认 600 秒。客户端超时不取消后端工作。
