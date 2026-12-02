# 实验七 测试记录（软件侧）

记录时间：2026-12-01
环境：Windows，bundled Python 3.x，无 pyserial；STM32F407ZET6 开发板本轮**未接入**。

## 1. 协议单元测试

命令：

```bat
cd Host
python tools\test_protocol.py
```

结果：**37/37 通过**。覆盖：

- ENV 字段解析、负数温度、一位小数；
- ERR 三种 code（TIMEOUT / WIDTH / CHECKSUM）；
- ERR 不改写 `temp` / `humi` / `received_ts`，只更新 `status` 与 `last_error`；
- 非法 seq、字段缺失、未知关键字；
- history 只在有效 ENV 时追加，最多 180 条；
- 未知上行行只 WARN，不中断解析。

## 2. HTTP / 页面 / 8766 / 9000 测试

先启动模拟服务（`test_api.py` 默认连 18765/18766/19000）：

```bat
python lab7_host.py --simulate --seed-history 180 --http-port 18765 --event-port 18766 --bridge-port 19000
```

另开一个窗口：

```bat
python tools\test_api.py
```

如果服务用的是默认 8765/8766/9000，则用
`python tools\test_api.py --base http://127.0.0.1:8765 --event-port 8766 --bridge-port 9000`。

结果：**80/80 通过**。重点项：

| 项目 | 实测 |
| --- | --- |
| `/` 页面 | 200，27 124 B，含“环境趋势”“使用上位机时间校准开发板” |
| `/api/data` | 200，`connected=true`、`sample.seq` 连续、`history` 长度 180 |
| 第一次 `POST /api/sync` | 202，`sync.state` 3 s 内到 `ok`，`acks=8`，`device_time` 正确 |
| 第二次连续点击 | 409 `{"ok":false,"error":"busy"}` |
| 8766 事件流 | 收到 `HELLO`，随后收到 `ENV` 行 |
| 9000 串口桥 | 收到原始上行 `ENV,187,...` |
| 中文消息 | `开发板已确认校时成功`，JSON 未转义 |

## 3. stale（7 秒过期）

```bat
python lab7_host.py --simulate --scenario stale --http-port 18785
```

| 时刻 | 实测 |
| --- | --- |
| 停止上报约 2 s | `stale=false`，`age_s=6.82` |
| 停止上报约 9 s | `stale=true`，`age_s=13.88`，`sample.valid=true`、`temp/humi` 仍为最后有效值 |

结论：过期判定按请求时刻计算，且过期后保留最后有效数值 —— 满足 T8。

## 4. error（ERR 不污染数值）

```bat
python lab7_host.py --simulate --scenario error --http-port 18795
```

实测 `stats={"env":4,"err":1}`、`last_error="TIMEOUT"`，`history` 跳过失败序号；
下一条 ENV 到达后 `sample.status` 回到 `OK`。

## 5. 局域网 / 手机可达性

在 `--bind 0.0.0.0` 的服务上：

| 地址 | 结果 |
| --- | --- |
| `http://127.0.0.1:18785/api/data` | 200 |
| `http://10.0.109.145:18785/api/data` | 200 |
| `http://10.0.109.145:18785/` | 200，27 124 B |

在 `--bind 127.0.0.1` 的服务上，LAN IP 连接被拒绝（符合预期，启动日志会提示
“网页（手机）：未开放”）。这证明网页不依赖电脑本机浏览器，手机同一热点可直接访问。

> 手机真机未在本次环境中操作；T10 的“手机浏览器打开”需要用户用手机复验一次。

## 6. 真实串口后端

```bat
python lab7_host.py --list
python lab7_host.py --port COM1 --http-port 18775 --no-events --no-bridge
```

实测：

- `--list` 输出 `COM1 \Device\Serial0`（无 pyserial，走注册表）；
- `COM1` 打开成功，日志 `串口已打开：COM1 @ 115200 8N1`，HTTP 正常启动。

说明 `Win32Serial` 的 `CreateFileW` / `SetCommState` / `SetCommTimeouts` 路径可用。
COM1 是主板串口，没有数据，因此只验证了“能打开、能读线程运行”，没有验证真实 STM32 数据。

## 7. 固件构建

| 构建 | 命令 | 结果 |
| --- | --- | --- |
| AC5（µVision 5.21a，用户双击 F7 的实际路径） | `tools\build.bat` | `Code=12044 RO-data=12884 RW-data=72 ZI-data=1808`，0 Error / 0 Warning，生成 HEX |
| AC6（手册路线 B） | `python tools\build_ac6.py --clean` | 34 个单元 `[ok]`，`RO 61240 / RW 1964 / ROM 61316`，生成 `ac6build\Lab7_EnvWeb.hex`（172 512 B） |

## 8. 未能自动验证的部分（需实机/手机）

| 验收 | 原因 | 建议复验 |
| --- | --- | --- |
| T1 上电 2 s 内 | 无硬件 | 上电看 LCD 与串口：`READY` 立即出现，第一组温湿度约 2.1 s |
| T3 拔 DHT11 只报一次 ERR | 无硬件 | 拔下 DHT11，串口应每 2.1 s 一条 `ERR,...,TIMEOUT`，不刷屏 |
| T4 ERR 不重启/计数不清零 | 无硬件 | 看 `seq` 继续递增、LCD 时钟不停 |
| T9 USB 拔插自动重连 | 无硬件 | 拔 USB 后网页“已断开”，插回后自动恢复、`stats.reconnects` +1 |
| T10 手机打开 | 无手机 | 手机连同一热点，访问 `http://<电脑IP>:8765` |

模拟场景 `flapping` 只制造“数据断流”，不会把 `connected` 置 false，因此不能替代 T9；
真实拔插会走 `LinePump` 的 `OSError → _drop_link() → _wait_reconnect()` 路径。

## 9. 关于截图

Edge headless 在本沙箱被禁止命名管道（`platform_channel.cc:187 … 拒绝访问 (0x5)`），
无法自动截图。页面证据以 `test_api.py` 的结构断言（标题、卡片、按钮、Canvas、
响应式 viewport）与 `GET /` 的字节数为准；报告中的界面图需要用户在本机浏览器截一张。
