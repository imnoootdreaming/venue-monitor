# 翔安羽毛球空场提醒

在 Windows 电脑上，用**自己的微信和厦大体育账号**查询翔安校区羽毛球场。每天北京时间 09:00–19:00，程序默认每 4 分钟检查今天和明天 10:00–21:00 的场次。新发现空场时，提醒会列出日期、时段、场号和价格。

## 新用户首次使用

准备一台 64 位 Windows 10/11 电脑，安装桌面微信和 uv。在微信里用自己的账号打开「厦大体育」，先手动确认能看到「场馆预约 → 羽毛球 → 翔安校区羽毛球场」。实际可查范围取决于学校给该账号的权限。[uv 官方安装说明](https://docs.astral.sh/uv/getting-started/installation/)

### 1. 克隆并初始化

安装 Git，在 GitHub 仓库页面通过 **Code → HTTPS** 复制克隆地址。在自己有写入权限的目录打开 PowerShell，依次运行下面的命令，并按提示粘贴地址。

```powershell
$repoUrl = Read-Host "粘贴 GitHub 仓库的 HTTPS 克隆地址"
git clone $repoUrl Auto-Check-Badminton
cd Auto-Check-Badminton
.\badminton.cmd setup
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

uv 根据锁文件准备 Python 3.12 和项目的 `.venv`。首次安装需要联网。每位使用者各自创建 `.env`；模板默认使用 Windows 桌面通知，可以先用它跑通流程。

### 2. 绑定自己的微信会话

保持桌面解锁，确认微信当前登录的是要接收余量信息的本人账号，并只打开一个「厦大体育」窗口。在刚才的 PowerShell 运行：

```powershell
.\badminton.cmd bind
.\badminton.cmd inspect
```

`bind` 会安装绑定所需的额外依赖，临时将小程序切到前台，进入翔安羽毛球场馆。它会先向学校服务验证本人可以查询场次，成功后将会话加密保存到本目录的 `.runtime/sports-session.dpapi`。学校账号密码、微信密码和 Cookie 均无需填入 `.env`。日常轮询直接使用 HTTP，其他应用可以留在前台。

`inspect` 用于验收。正常输出包含今天、明天两条记录，每天各“已读取 110 个目标格”。“空场 0”表示成功读取后的结果；“余量未知”表示该日期尚未成功核实。这个命令只显示结果，不发通知或更新去重记录。

### 3. 配置自己的通知并启动

用文本编辑器打开本机的 `.env`，选择一个渠道。手机通知需要填入**自己手机或群的配置**。保存后执行：

```powershell
.\badminton.cmd test-notify
.\badminton.cmd run
```

先确认自己的设备收到了「翔安羽毛球 · 通知测试」，再保持 `run` 进程运行。电脑可以锁屏、小程序可以最小化。保持 Windows 用户登录、电脑开机联网，并避免休眠。按 Ctrl+C 停止。想立即检查一次并发送新空场提醒时，使用 `.\badminton.cmd once`。

## 通知配置

| 设备或渠道 | 本机 `.env` 设置 |
|---|---|
| Windows 桌面 | `NOTIFY_CHANNEL=desktop`，无需密钥 |
| iPhone · Bark | `NOTIFY_CHANNEL=bark`，将 Bark 应用显示的设备密钥填入 `BARK_DEVICE_KEY`。只填密钥部分 |
| Android · ntfy | `NOTIFY_CHANNEL=ntfy`，将主题名填入 `NTFY_TOPIC`。在手机 ntfy 应用选择 `https://ntfy.sh` 并订阅相同主题；使用受保护主题时，电脑另填有发布权限的 `NTFY_TOKEN`，手机使用有读取权限的账号 |
| 微信 · Server 酱 | `NOTIFY_CHANNEL=serverchan`，在 `SERVERCHAN_SENDKEY` 填自己的 SendKey |
| 企业微信群机器人 | `NOTIFY_CHANNEL=wecom`，在 `WECOM_WEBHOOK` 填目标群机器人的完整 Webhook |

Android 用户可以在 PowerShell 运行 `[guid]::NewGuid().ToString('N')` 生成随机主题。公开主题的名称也应保密。iPhone、Android 均需允许应用显示系统通知。[Bark iOS](https://apps.apple.com/cn/app/id1403753865) · [ntfy 手机指南与下载](https://docs.ntfy.sh/subscribe/phone/)

`.env` 中的同名通知配置优先于系统环境变量。修改后重启监控；轮询间隔在 `config.toml` 的 `interval_minutes` 中设置。推送服务“已受理”与手机实收可用 `test-notify` 分别核对。

## 换电脑、登录过期与排查

- **换电脑或换使用者**：从第 1 步开始，将仓库克隆到新目录。每个人独立绑定和配置通知，两人的会话、通知目标以及空场去重记录都各自独立。
- **登录过期**：程序会通过所选渠道提醒一次。用原来的 Windows 用户重新登录本人小程序，执行 `.\badminton.cmd bind`，然后用 `inspect` 核对。常驻进程下一轮会重新读取会话。会话使用 Windows DPAPI 保护，通常与当前用户及电脑绑定。[Microsoft DPAPI 文档](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)
- **绑定时找不到窗口**：确认使用 Windows 桌面微信，解锁桌面，保留唯一的「厦大体育」小程序窗口，并先在其中手动进入一次场馆。
- **同一空场没有重复通知**：持续空闲只提醒一次。场次关闭后再开放会再次提醒。发送失败会在下一次重新确认空闲后重试；短于轮询间隔的空场可能错过。
- **场次显示未知**：两天分别处理。返回缺格、日期错配或网络失败时，保留受影响日期的上一次状态。`.runtime/monitor.log` 保存本机日志，`.runtime/state.sqlite3` 保存去重状态。需要与页面对照时可运行 `.\badminton.cmd inspect --backend desktop`，按提示切回已打开的翔安羽毛球详情页。前台对照模式需要小程序可见。
- **直接使用 uv**：绑定用 `uv run --locked --group binding python monitor.py bind`。其他动作使用 `uv run --locked python monitor.py inspect` 等对应命令。

## 仓库与个人配置

仓库包含绑定和只读查询所需的 `xmu_sports/` 模块。分享时发送 GitHub 仓库地址即可。通知模板 `.env.example` 的密钥栏应保持空白，每个人在本机的 `.env` 中填写自己的配置。

`.gitignore` 已排除 `.env`、`.runtime/`、虚拟环境、加密会话和运行日志。提交新文件前，用 `git diff --cached --name-only` 核对将要提交的路径。忽略规则只对未跟踪文件生效；已经公开过的密钥需要在服务端更换。[Git 官方说明](https://git-scm.com/docs/gitignore)
