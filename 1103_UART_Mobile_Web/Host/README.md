# Lab7 上位机与手机网页

把 STM32 通过 USART1 上报的 `ENV` / `ERR` / `ACK` / `TIME` 文本行接成一条本地数据链路：

```
STM32 ──USB 串口──> lab7_host.py ──HTTP :8765──> 手机 / 电脑浏览器
                         │
                         ├── :8766  JSON Lines 事件流（可选）
                         └── :9000  TCP 串口桥（可选）
```

只用 Python 标准库实现：**没有 pyserial 也能在 Windows 上直接连 COM 口**
（内置 `Win32Serial`，ctypes 调 kernel32）。模拟模式不需要任何硬件。

## 1. 文件

| 文件 | 作用 |
| --- | --- |
| `lab7_host.py` | 上位机主程序：串口解析、缓存、HTTP 服务、校时工作线程、事件流、串口桥 |
| `web/index.html` | 手机网页（单文件，内嵌 CSS/JS/Canvas，无外部依赖） |
| `tools/test_api.py` | HTTP / 页面 / 8766 / 9000 共 80 项自测 |
| `tools/test_protocol.py` | 协议、ERR 语义、非法帧、history 共 37 项自测 |
| `run_host.bat` | 启动器：自动找 `python` 或 `py -3`，找不到时提示安装 |
| `requirements.txt` | 可选依赖说明（pyserial） |

## 2. 环境

- Windows 10/11，Python 3.8+（**不需要** pip 安装任何包）；
- 可选：`pip install pyserial`，装了会优先使用 pyserial；不装则 Windows 自动用内置
  `Win32Serial`，非 Windows 平台必须装 pyserial；
- 手机与电脑在同一局域网（或电脑开移动热点，手机连该热点）。

> 教室电脑若没有 Python，可把整个 `Host` 目录拷到有 Python 的电脑；或者只把
> `lab7_host.py` 与 `web` 目录一起拷走，二者必须保持相对位置。
> 如果命令行输入 `python` 弹出微软商店，说明那是占位符，先装 Python 3.10+ 并勾选
> “Add python.exe to PATH”；`run_host.bat` 会自动跳过这个占位符。

## 3. 快速开始

### 3.1 无硬件：模拟模式

```bat
cd Host
python lab7_host.py --simulate --seed-history 180
:: 或者直接双击 run_host.bat，等价于：
:: run_host.bat --simulate --seed-history 180
```

浏览器打开 `http://127.0.0.1:8765`。模拟板每 2.1 s 产生一条 ENV，并预填 180 个历史点，
和老师给的参考效果一致。

手机访问：命令行启动日志会打印
`网页（手机）：http://<电脑IP>:8765`，让手机连同一热点后输入该地址。

### 3.2 真实开发板

```bat
python lab7_host.py --list          :: 先看 COM 口
python lab7_host.py --port COM7     :: 换成实际端口
```

默认 `--bind 0.0.0.0`，手机可直接访问；如果只想本机调试，加 `--bind 127.0.0.1`。

### 3.3 其它常用命令

```bat
python lab7_host.py --simulate --scenario error       :: 每 3 次采样造 1 次 ERR
python lab7_host.py --simulate --scenario stale       :: 5 条后停止上报，验证 7 s 过期
python lab7_host.py --simulate --scenario flapping    :: 周期性断流，验证断线/恢复 UI
python lab7_host.py --port COM7 --inject "FF 1A 0C 01 02 10 14 07"
python lab7_host.py --port COM7 --probe               :: 只发 0xFF 看 ACK
```

## 4. 参数

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--port COMx` | 无 | 真实串口名；与 `--simulate` 二选一 |
| `--baud` | `115200` | 串口波特率 |
| `--simulate` | 关 | 使用虚拟开发板，无需硬件 |
| `--scenario` | `normal` | `normal` / `error` / `stale` / `flapping` |
| `--seed-history N` | `0` | 模拟模式预填 N 个历史点（最多 180） |
| `--http-port` | `8765` | 网页与 `/api/*` |
| `--event-port` | `8766` | JSON Lines 事件流 |
| `--bridge-port` | `9000` | 原始 TCP 串口桥 |
| `--bind` | `0.0.0.0` | HTTP 绑定地址；手机访问必须不是 127.0.0.1 |
| `--bind-events` / `--bind-bridge` | 同 `--bind` | 单独指定监听地址 |
| `--no-events` / `--no-bridge` | 关 | 关闭 8766 / 9000，只留网页 |
| `--list` | — | 列出串口后退出 |
| `--inject "AA BB ..."` | — | 打开串口、发送十六进制字节、打印收到的行后退出 |
| `--probe` | — | 等价于 `--inject FF`，用于确认 ACK 链路 |
| `--probe-wait` | `1.0` | `--inject/--probe` 收行等待秒数 |
| `--log-file` | 无 | 同时把日志写入文件 |
| `--verbose` | 关 | 打印 DEBUG 日志 |

## 5. HTTP 接口

### 5.1 `GET /api/data`

返回最近一次有效 ENV、180 条历史、连接/过期状态与统计：

```json
{
  "ok": true,
  "now": "2026-12-01 16:44:08",
  "connected": true,
  "simulated": false,
  "stale": false,
  "age_s": 0.4,
  "stale_after_s": 7,
  "sample": {
    "seq": 1490, "temp": 20.8, "humi": 63.0,
    "status": "OK", "valid": true,
    "device_date": "2026-12-01", "device_time": "16:20:03",
    "received_at": "2026-12-01 16:20:03"
  },
  "history": [{"ts": 1796106003.4, "seq": 1490, "temp": 20.8, "humi": 63.0}],
  "stats": {"env": 1490, "err": 12, "acks": 8200, "reconnects": 0, "bytes": 120000},
  "sync": {"id": 3, "state": "ok", "message": "开发板已确认校时成功", "acks": 8}
}
```

关键语义：

- `stale` 在**每次请求时**用 `now - received_ts > 7` 重新计算，不是收到消息时算一次；
- `sample` 只保存最后一次**有效** ENV；ERR 只改 `status` / `last_error`，不覆盖温湿度；
- `history` 最多 180 条，只在有效 ENV 时追加；
- `connected` 与 `stale` 独立：USB 拔掉应显示“已断开”，而不是“数据过期”；
- `now`、`received_at`、`device_time` 全部为**北京时间（UTC+8）**，由上位机显式换算，不依赖电脑系统时区。

### 5.2 `POST /api/sync`

立即返回 **202**（已排队），结果通过后续 `GET /api/data` 的 `sync` 字段查询；
已有请求在排队/执行时返回 **409** `{"ok":false,"error":"busy"}`。

校时流程（`SyncWorker`）：

1. 发送 `0xFF`，等待对应的 `ACK`（0.8 s 超时），容忍 `TIME,INVALID,PROBE`；
2. 发送 7 字节日期时间帧；
3. 收满 7 条 `ACK` 并等到 `TIME,OK` 或 `TIME,INVALID`（3 s 超时）；
4. 只有 `TIME,OK` 才把 `sync.state` 置为 `ok`。

### 5.3 其它

| 路径 | 返回 |
| --- | --- |
| `GET /` | `web/index.html` |
| `GET /api/health` | `{"ok": true}` |
| `GET /favicon.ico` | 204 |

## 6. 端口与 IP 归属

| 端口 | 所在机器 | 用途 |
| --- | --- | --- |
| 8765 | 电脑 | 手机/电脑浏览器打开网页，`/api/data`、`/api/sync` 也在这里 |
| 8766 | 电脑 | JSON Lines 事件流，一行一个 ENV/ERR/TIME/ACK，便于脚本观察 |
| 9000 | 电脑 | TCP 串口桥：收到的是串口原始上行，写入的字节原样发往串口，可替代串口助手 |

本实验**不使用 ESP8266**：开发板通过板载 USB 转串口直连电脑，手机只访问电脑的 8765。
如果以后把 USART 换成 ESP8266 透传，ESP 会从热点 DHCP 得到自己的 IP（如
`192.168.137.2`），电脑通常是网关 `192.168.137.1`；那时 9000 应该放在 ESP 上，
8765/8766 仍放在电脑上。报告里已按这个边界说明。

Windows 防火墙第一次会弹“是否允许 Python 访问网络”，必须允许**专用网络**；
手机打不开时先检查：① 是否 `--bind 0.0.0.0`；② 是否同一热点；③ 防火墙；
管理员可双击 `open_firewall_admin.bat`（弹 UAC 时点“是”），自动删除旧的阻止规则并放行 TCP 8765。
④ 热点是否开了“AP 隔离”。

## 7. 无 pyserial 时的串口实现

`open_serial_port()` 的优先级：

1. 装了 pyserial → `serial.Serial(port, baud, 8N1, timeout=0.1)`；
2. Windows 且没装 → `Win32Serial`（`CreateFileW("\\\\.\\COMx")` + `SetCommState` +
   `SetCommTimeouts` + `ReadFile`/`WriteFile`）；
3. 其它平台且没装 → 提示安装 pyserial 并退出。

`Win32Serial` 只实现本实验需要的 115200 8N1、无流控、100 ms 读超时；
`--list` 在无 pyserial 时读注册表 `HARDWARE\DEVICEMAP\SERIALCOMM`。

## 8. 自测

```bat
python tools\test_protocol.py
:: test_api.py 默认连 18765/18766/19000，所以服务也起在这三个端口
python lab7_host.py --simulate --seed-history 180 --http-port 18765 --event-port 18766 --bridge-port 19000
python tools\test_api.py
```

期望：`37/37` 与 `80/80`。`test_api.py` 默认连 `http://127.0.0.1:18765`、
`127.0.0.1:18766`、`127.0.0.1:19000`；如果服务用的是默认的 8765/8766/9000，
就改成：

```bat
python tools\test_api.py --base http://127.0.0.1:8765 --event-port 8766 --bridge-port 9000
```

## 9. 排错

| 现象 | 处理 |
| --- | --- |
| `HTTP 端口 8765 监听失败` | 端口被占用：换 `--http-port`，或结束占用进程（`netstat -ano | findstr :8765`） |
| `无法打开串口 COMx` | 串口被串口助手/Keil 占用；关掉它们，或换口 |
| 手机打不开网页 | 检查 `--bind 0.0.0.0`、同一热点、防火墙、AP 隔离 |
| 页面一直“等待数据” | 串口没数据：确认波特率 115200、TX/RX 没接反、固件已发 `READY` |
| `stale` 一直为 true | 板子停了或 DHT11 连续失败；看 `stats.err` 与 `last_error` |
| 校时 `timeout` | 检查 0xFF 是否收到 ACK；串口是否被别的程序占用 |

## 10. 已知限制

- 只支持一个串口、一个校时请求串行执行；
- `history` 只在内存，重启上位机后清空；
- 9000 桥不做鉴权，只适合在可信局域网使用；
- 网页不依赖外网 CDN，离线可用；
- 真实硬件上的 T1/T3/T4/T9 需要在开发板上做，软件模拟只能覆盖协议与状态机。
