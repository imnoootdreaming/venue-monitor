# 某大学羽毛球与健身房预约提醒

## Windows 桌面窗口

双击项目目录中的 **场馆提醒.exe**。请保留整个项目文件夹。新电脑需要安装桌面微信和 uv，首次打开时启动器会联网准备 Python 环境。已有完整环境时可直接打开。

1. 选择翔安或思明校区。首次使用请登录电脑微信，打开一个「厦大体育」小程序窗口，再点 **绑定我的账号**。
2. 勾选羽毛球、健身房或两项。在项目右侧点击时段，勾选一个或多个实际场次，点击 **确定**。支持不连续的时段，切换校区后会显示对应场次。
3. 展开 **通知方式**，独立勾选桌面通知、Bark、ntfy、Server 酱或企业微信，并填写所选渠道的配置。点 **测试当前配置** 试发，确认设备收到后点 **保存**。主界面的 **测试通知** 使用已保存的设置，监控运行时也可测试。桌面窗口将通知配置加密保存在本机 `.runtime/desktop-notifications.dpapi`，命令行继续使用原有配置。
4. 点击 **只查一次** 查看今天和明天的余量。点击 **开始监控** 持续检查。监控时可以最小化窗口，点击 **停止监控** 后可修改设置。关闭窗口会结束本窗口启动的任务。登录过期时，从 **账号绑定** 重新绑定。

绑定返回头像或昵称时，右上角自动显示。默认头像为羽毛球，默认昵称为「教练我要打羽毛球」。头像仅用于展示。点击 **已绑定 ▾** 可以退出账号。

每次执行账号绑定都会在项目的 `logs/` 目录生成一份 `binding-日期-时间-编号.log`，记录窗口导航、场次验证、会话保存和自动关闭窗口的结果与耗时。

窗口首次读取现有配置，之后将自己的选择保存在本机 `.runtime/desktop-preferences.json`。命令行仍使用 `config.toml`。启动器源码在 `windows/VenueLauncher.cs`。

**日常监控默认通过 HTTP 在后台运行。** 绑定本人账号后，启动 `.\badminton.cmd run`，就可以使用其他软件、最小化「某某体育」或锁屏。保持监控进程运行、Windows 用户已登录、电脑联网且不休眠即可。

程序默认每天北京时间 09:00–19:00 每分钟检查今天和明天的余量。在 `config.toml` 修改 `monitor_start`、`monitor_end` 可调整每日检查时间。在 `[slot_windows]` 中分别设置羽毛球和健身房关心的场次，留空数组表示该项目的全部时段。配置文件的注释列出了每个场馆的完整时段。修改后重启监控。

在 `config.toml` 用 `campus` 选一个校区，用 `sports` 选项目。下例检查思明的羽毛球和健身房。改成 `campus = "翔安"` 即可切回翔安。旧配置没有 `campus` 时默认使用翔安。保存后重启监控。

```toml
campus = "思明"
sports = ["badminton", "gym"]
```

| 订阅项目           | 配置                            |
| ------------------ | ------------------------------- |
| 只查羽毛球（默认） | `sports = ["badminton"]`        |
| 只查健身房         | `sports = ["gym"]`              |
| 两项都查           | `sports = ["badminton", "gym"]` |

## 新用户首次使用

准备一台 64 位 Windows 10/11 电脑，安装桌面微信和 uv，并准备能访问所选场馆的本人账号。[uv 官方安装说明](https://docs.astral.sh/uv/getting-started/installation/)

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

### 2. 首次绑定，然后验证后台查询

首次绑定或登录过期后重新绑定时，解锁桌面，用本人账号登录微信和「厦大体育」，只打开一个该小程序窗口。运行下面的命令，程序会临时将小程序切到前台，打开所选的第一个场馆，并验证所有订阅项目的查询权限。

```powershell
.\badminton.cmd bind
```

`bind` 会安装绑定所需的额外依赖，向学校服务验证查询权限，成功后将会话加密保存到 `.runtime/sports-session.dpapi`。看到“本人会话已加密保存”后，就可以最小化小程序。回到 PowerShell 验证后台查询：

```powershell
.\badminton.cmd inspect
```

默认的 `inspect`、`once` 和 `run` 都使用 HTTP 后台查询。`inspect` 按场馆和日期显示结果。“可预约 0”表示已核实该日没有余量，“读取失败”表示该日余量未知。`inspect` 只显示结果，不发送提醒或更新去重记录。

### 3. 配置自己的通知并启动

用文本编辑器打开本机的 `.env`。仅需电脑提醒时保留 `NOTIFY_CHANNEL=desktop`。需要手机和电脑同时提醒时，选择手机渠道并填写**自己手机或群的配置**，例如 iPhone 使用 `NOTIFY_CHANNEL=bark` 和自己的 `BARK_DEVICE_KEY`。保存后执行：

```powershell
.\badminton.cmd test-notify
.\badminton.cmd run
```

确认自己的设备收到所选场馆的测试消息后，保留运行 `run` 的终端即可。按 Ctrl+C 停止。想立即检查一次并发送新时段提醒时，使用 `.\badminton.cmd once`。

### 修改查询间隔

1. 如果监控正在运行，在运行监控的终端按 `Ctrl+C` 停止。
2. 在项目目录运行 `notepad .\config.toml`，找到 `interval_minutes = 1`。将等号右侧的数字改为需要的分钟数并保存。例如，`interval_minutes = 3` 表示每 3 分钟查询一次。支持 1 到 600 的整数。
3. 运行 `.\badminton.cmd run` 重新启动。若设为 3，启动日志应显示“监控已启动，每 3 分钟检查两天余量”。修改间隔后可以继续使用原有账号绑定。

## 通知配置

Windows 桌面提醒默认开启。在 `.env` 选择 Bark、ntfy、Server 酱或企微后，空场提醒、登录失效提醒和测试消息会并行发到所选渠道和桌面。若只想接收手机通知，将 `config.toml` 中的 `desktop_notifications` 改为 `false`，然后重启监控。选择 `NOTIFY_CHANNEL=desktop` 时，桌面只收到一份。

| 设备或渠道       | 本机 `.env` 设置                                                                                                                                                                       |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Windows 桌面     | `NOTIFY_CHANNEL=desktop`，无需密钥                                                                                                                                                     |
| iPhone · Bark    | `NOTIFY_CHANNEL=bark`，将 Bark 应用显示的设备密钥填入 `BARK_DEVICE_KEY`。只填密钥部分                                                                                                  |
| Android · ntfy   | `NOTIFY_CHANNEL=ntfy`，将主题名填入 `NTFY_TOPIC`。在手机 ntfy 应用选择 `https://ntfy.sh` 并订阅相同主题；使用受保护主题时，电脑另填有发布权限的 `NTFY_TOKEN`，手机使用有读取权限的账号 |
| 微信 · Server 酱 | `NOTIFY_CHANNEL=serverchan`，在 `SERVERCHAN_SENDKEY` 填自己的 SendKey                                                                                                                  |
| 企业微信群机器人 | `NOTIFY_CHANNEL=wecom`，在 `WECOM_WEBHOOK` 填目标群机器人的完整 Webhook                                                                                                                |

Android 用户可以在 PowerShell 运行 `[guid]::NewGuid().ToString('N')` 生成随机主题。公开主题的名称也应保密。iPhone、Android 均需允许应用显示系统通知。[Bark iOS](https://apps.apple.com/cn/app/id1403753865) · [ntfy 手机指南与下载](https://docs.ntfy.sh/subscribe/phone/)

`.env` 中的同名通知配置优先于系统环境变量。修改通知配置后重启监控，可以用 `test-notify` 核对推送服务是否受理以及手机是否收到。

## 换电脑、登录过期与排查

- **换电脑或换使用者**：从第 1 步开始，将仓库克隆到新目录。每个人独立绑定和配置通知，两人的会话、通知目标以及空场去重记录都各自独立。
- **登录过期**：程序会通过所选渠道提醒一次。用原来的 Windows 用户重新登录本人小程序，执行 `.\badminton.cmd bind`，然后用 `inspect` 核对。常驻进程下一轮会重新读取会话。会话使用 Windows DPAPI 保护，通常与当前用户及电脑绑定。[Microsoft DPAPI 文档](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)
- **绑定时找不到窗口**：确认使用 Windows 桌面微信，桌面已解锁，并且只打开了一个「厦大体育」小程序窗口。如果绑定能找到窗口却无法进入场馆，可手动进入场馆核对账号权限。
- **同一空场没有重复通知**：每个渠道单独记录发送结果。同一场次持续空闲时，已受理的渠道跳过，失败的渠道会在下一轮确认仍有空场后重试。场次关闭后重新开放会再次提醒。短于轮询间隔的空场可能错过。
- **场次显示未知**：按场馆、日期分别处理。返回缺格、日期错配或网络失败时，保留受影响日期的上一次状态。`.runtime/monitor.log` 保存本机日志。翔安沿用原有去重记录，思明使用独立的 `siming-badminton-state.sqlite3` 和 `siming-gym-state.sqlite3`。
- **可选的前台对照**：仅订阅翔安羽毛球时可以运行 `.\badminton.cmd inspect --backend desktop`，按提示切回翔安羽毛球详情或未选场次的余量页。其他订阅使用默认 HTTP 后端。
- **直接使用 uv**：绑定用 `uv run --locked --group binding python monitor.py bind`。其他动作使用 `uv run --locked python monitor.py inspect` 等对应命令。

## 仓库与个人配置

仓库包含绑定和只读查询所需的 `xmu_sports/` 模块。分享时发送 GitHub 仓库地址即可。通知模板 `.env.example` 的密钥栏应保持空白，每个人在本机的 `.env` 中填写自己的配置。

`.gitignore` 已排除 `.env`、`.runtime/`、虚拟环境、加密会话和运行日志。提交新文件前，用 `git diff --cached --name-only` 核对将要提交的路径。忽略规则只对未跟踪文件生效；已经公开过的密钥需要在服务端更换。[Git 官方说明](https://git-scm.com/docs/gitignore)
