# devdeck

[English](README.md) | [日本語](README.ja.md) | **简体中文**

在浏览器标签页中使用运行在你自己 Linux 服务器上的 AI 编程 CLI（Claude Code、Codex、Antigravity CLI、opencode）。
用手机或电脑打开项目，告诉 AI 要做什么，然后关掉标签页：AI 会继续在服务器上工作，完成或需要你时会给手机发通知。

devdeck 在 tmux 中运行真正的 CLI，并把它们的终端显示在浏览器里。它从不解析 CLI 的输出，所以 CLI 更新也不会让它失效。

## 功能

- **项目即标签页**：创建、打开、停止和删除项目；一个项目 = 一个标签页 = 一个 AI。
  手机（输入框、特殊按键、滑动滚动）和电脑（多个标签页、Ctrl+V 粘贴图片）都能用。
- **四种 AI 工具**：自动安装 Claude Code、Codex、Antigravity CLI 和 opencode，它们共享同一套规则
  （`~/.agents/AGENTS.md`）、技能和 MCP 服务器（Context7、Playwright、basic-memory）。
- **图片和文本**：可以把截图附给 AI；也可以把屏幕显示为纯文本，方便复制或打开 URL。
- **GitHub 备份**：每个项目都有一个私有仓库，每次提交都会自动推送。
- **部署**：让 AI “部署一下”，应用就会作为独立的 Tailscale 设备在你的服务器上运行
  （`https://<应用名>.<tailnet>.ts.net`）。只有在你批准后才会公开到互联网（Funnel）。
- **长期记忆**：`~/knowledge` 是所有 AI 共同读写的 Markdown 笔记（Obsidian 格式），新项目可以借鉴以前的项目。
- **自选模型**：opencode 可以使用 DeepSeek、OpenAI、OpenRouter、你电脑上的 Ollama、Google Colab 或任何 OpenAI 兼容的
  服务器。API 密钥在管理页面中设置，不会进入 devbox。
- **通知**：ntfy 和/或 Discord，在管理页面中设置。
- **语言**：English、日本語、简体中文。

## 安全设计

devdeck 让 AI 在“跳过权限确认”的模式下使用 shell，因此整个设计以隔离为前提：

- **只能通过你的 tailnet（[Tailscale](https://tailscale.com)）访问。** 服务器和路由器都不需要开放端口。除了 Tailscale 登录之外，还只有你允许的设备才能打开。
- **AI 运行在容器（devbox）中**，可以访问互联网，但**无法访问你的家庭网络、服务器本身、其他容器或 tailnet 上的其他设备**（`host/firewall.sh`）。它也无法使用 Docker。
- **部署由单独的服务完成**，Docker 配置由该服务生成：项目无法要求 privileged 模式、主机目录或 Docker 权限。应用和镜像构建同样只能访问互联网。
- **机密信息放在 AI 接触不到的地方**：你的 Tailscale 密钥、通知 URL、opencode 的 API 密钥和应用密钥都保存在 devbox 之外。

尽管如此，请把它看作是把一台沙箱机器的 shell 交给别人：AI 可以使用你在 devbox 中登录的账号（GitHub、AI 服务）以及互联网上的任何东西。

## 准备条件

- 一台常开的 64 位 Linux 服务器（x86_64；arm64 未测试），装有 **Docker Engine** 和 **Compose 插件**（`docker compose`）。内存至少 4 GB，建议 8 GB 以上；约 20 GB 可用磁盘空间。
- 主机上的 **iptables**（Ubuntu、Debian、Fedora 等都自带）以及用于一次性安装防火墙的 sudo。
- 一个 **Tailscale** 账号（免费版即可），并在你要使用 devdeck 的设备上安装 Tailscale。服务器本身不需要安装 Tailscale。
- 你要使用的 AI 工具的账号：Claude（Pro/Max 或 API）、ChatGPT（用于 Codex）、Google（Antigravity）；opencode 需要 API 密钥（DeepSeek、OpenAI、OpenRouter 等）或你自己的模型服务器。
- **GitHub** 账号：每个项目都会备份到私有仓库，因此需要 `gh auth login`。
- 可选：ntfy 或 Discord（通知）。

## 安装

### 1. 准备 Tailscale

在 [Tailscale 管理后台](https://login.tailscale.com/admin)：

1. **DNS**：确认已启用 **MagicDNS** 和 **HTTPS Certificates**。
2. **Settings → Keys → Generate auth key**：打开 **Reusable**。devdeck、管理页面以及你部署的每个应用都会用这个密钥加入 tailnet。
   - auth key 有有效期（最长 90 天）。过期后，在把新密钥写入 `.env` 并运行 `./devdeck.sh up` 之前，部署新应用会失败。已经运行的设备不受影响。
   - 可选：给密钥加一个标签（例如 `tag:devdeck`，需先在访问控制的 `tagOwners` 中定义）。带标签的设备不需要每 180 天重新登录。如果使用标签并想公开应用，还要在 `nodeAttrs` 中给该标签加上 `funnel` 属性。

### 2. 获取 devdeck 并运行 setup

```sh
git clone https://github.com/tamago532/devdeck.git
cd devdeck
./devdeck.sh setup
```

`setup` 会创建 `.env`，询问 auth key（输入内容不会显示），并创建 `data/` 和 `config/` 文件夹。请用属于 `docker` 组的普通用户运行，不要用 root。

### 3. 安装防火墙

```sh
sudo ./host/firewall.sh install
```

这会安装一个小型 systemd 服务，把 devdeck 的容器限制为只能访问互联网。可以先阅读脚本；`sudo ./host/firewall.sh remove` 可以再卸载。

### 4. 启动

```sh
./devdeck.sh up
```

首次启动会构建镜像，然后在 devbox 中安装 AI 工具，需要几分钟。`./devdeck.sh status` 会显示进度和 URL。

### 5. 允许你的设备

在手机或电脑上打开 `https://devdeck.<你的 tailnet>.ts.net`。第一次打开时，页面会提示该设备尚未获得许可，并显示类似这样的命令：

```sh
./devdeck.sh allow 100.101.102.103 my-phone
```

在服务器上运行它，然后刷新页面。之后可以在管理页面（`https://devdeck-admin.<你的 tailnet>.ts.net`）一键允许更多设备。

### 6. 登录 AI 工具和 GitHub

在 devdeck 中打开 **主目录终端**（devbox 中的普通 shell），运行需要的命令：

```sh
claude                     # Claude Code：按照登录链接操作
codex login --device-auth  # Codex：用验证码登录（浏览器方式无法用于服务器）
agy                        # Antigravity CLI
gh auth login              # GitHub（必需）：完成后才能创建项目
mcp-keys                   # 可选：供 AI 使用的 Tavily（网页搜索）/ Snyk 密钥（输入不显示）
```

然后在首页创建第一个项目。AI 会以计划模式开始：先询问你想做什么，在写任何东西之前提出计划。

### 7. 通知（可选）

在管理页面设置 **ntfy** 主题 URL（例如 `https://ntfy.sh/<一个很长的随机名称>`，然后在 ntfy 应用中订阅同一个主题）和/或 **Discord Webhook**（频道设置 → 整合 → Webhook），然后点击 **发送测试**。AI 完成工作或等待输入时、以及部署、批准和构建时都会通知你。点击通知即可打开对应项目。

### 8. 用 opencode 使用你自己选择的模型（可选）

[opencode](https://opencode.ai) 是第四种 AI 工具，可以使用你选择的模型：DeepSeek、OpenAI、OpenRouter 等 API，
或者在你自己的硬件上运行的模型（Ollama、llama.cpp、LM Studio 等）。

> **尚未测试。** 公开版的这一部分（管理页面的设置、deployer 中的中继、`opencode-setup`、模型选择、Colab 笔记本）
> 只是写好了，还没有完整运行过。特别是 **在 devdeck 服务器本身上运行的模型**（通过 `host.docker.internal` 使用服务器
> GPU 上的 Ollama）以及 **OpenAI 和 OpenRouter** 预设从未试过。同样的设计在作者自己的环境中可以配合 DeepSeek、另一台
> 电脑上的 Ollama 和 Colab 使用。如果出现问题，请提交 issue。

1. 在管理页面 **opencode 的 AI → 添加连接** 中选择类型，输入 API 密钥（输入不显示）并保存。保存后会立即测试连接。
   密钥保存在服务器的 `config/ai.json` 中，不会进入 devbox：opencode 访问 deployer（`$DEPLOYER_URL/ai/<名称>/v1`），
   由 deployer 附加密钥并转发请求。
2. 在首页选择 **opencode**，会出现 **模型** 列表，其中包含所有连接的模型；选择一个后创建项目。在 opencode 中可以用
   `/models` 之后切换模型。

**你电脑上的 Ollama**

- 在那台电脑上设置环境变量 `OLLAMA_HOST=0.0.0.0`（在网络上监听，而不仅是本机）和 `OLLAMA_CONTEXT_LENGTH=32768` 或更大
  （opencode 的第一个提示就约有 18,000 个 token，Ollama 的默认值不够），然后重启 Ollama。在 Windows 上，请在防火墙中
  允许专用网络上的 `ollama.exe`。
- 如果电脑在 tailnet 中，URL 为 `http://<电脑名>.<tailnet>.ts.net:11434`，否则为 `http://<局域网 IP>:11434`。
  在管理页面中填写相同的上下文长度。
- 你的 tailnet 策略必须允许 **devdeck-admin** 设备访问那台电脑（默认策略允许所有访问；如果你写了自己的规则，请允许
  11434 端口）。
- devdeck 的防火墙让 devbox 无法访问你的网络，但 deployer（其中不运行 AI）可以访问；中继就是通过它到达的。

**在 devdeck 服务器本身上运行的模型**：在主机上运行 Ollama（或其他服务器），让它也在 Docker 网桥上监听
（例如 `OLLAMA_HOST=0.0.0.0`；不要把该端口开放到互联网），然后使用 `http://host.docker.internal:11434`。未测试，见上文。

**Google Colab**（用 Colab 的 GPU 代替你自己的；所需的 L4 需要付费方案或计算单元）：
[`colab/inkling2mini_colab.ipynb`](colab/inkling2mini_colab.ipynb) 在 L4 GPU 上用 llama.cpp 运行 Inkling 2 Mini，
并以 `colab-inkling` 的名称加入你的 tailnet。

1. 在 Tailscale 访问控制中，向 `tagOwners` 添加 `"tag:colab": ["autogroup:admin"]`。如果你的策略允许所有设备互相访问，
   请加以限制，使 `tag:colab` 不能主动发起连接（它只需要被访问）。
2. 生成一个打开 **Reusable** 和 **Ephemeral**、带有标签 `tag:colab` 的 auth key。在 Colab 左侧的钥匙图标（Secrets）中
   将其添加为 `TS_AUTHKEY`，并允许笔记本访问。
3. 在管理页面添加连接：类型 **其他（OpenAI 兼容）**，名称 `colab`，URL `http://colab-inkling.<tailnet>.ts.net:8088`，
   上下文长度 `131072`。
4. 每次使用：在 Colab 中打开笔记本，选择 **L4** 运行时，运行到 4.5 为止的单元格并允许访问 Google 云端硬盘（第一次需要 10–20 分钟，并把构建和模型（约 18 GB）保存到云端硬盘；之后只需几分钟），然后在
   devdeck 中选择 `colab/inkling-2-mini`。用完后运行单元格 7 并删除运行时。

Colab 会断开空闲或运行时间过长的运行时（时长取决于你的方案），L4 在开启期间会持续消耗计算单元。断开后 opencode 只会
显示连接错误：重新启动笔记本（使用云端硬盘中的副本，只需几分钟），然后继续会话即可。长时间无人值守的工作请使用不会断开的模型
（API 或你电脑上的 Ollama）；在 opencode 中用 `/models` 可以在会话中途切换。

## 日常使用

| | |
|---|---|
| 新建项目 | 首页 → 名称、AI（opencode 还要选模型）→ **创建并打开** |
| 给 AI 下指示 | 在终端中输入（电脑）或使用输入框（手机） |
| 附加图片 | **图片** 按钮、Ctrl+V 或拖放（电脑） |
| 复制文本 / 打开 URL | **文本** 以纯文本显示屏幕 |
| 运行应用 | 让 AI 部署；在 **已部署** 中查看 URL，并可停止、启动或删除 |
| 公开应用 | AI 设置 `funnel: true`；你在管理页面批准 |
| 构建产物（apk、exe 等） | AI 运行 `publish-build`；文件会出现在服务器的 `data/builds/<项目>/` |
| 预览开发服务器 | 在 tailnet 中的设备上打开 `http://devdeck:<端口>` |

`~/knowledge`（服务器上为 `data/home/knowledge`）保存共享笔记。如有需要，可以用 Syncthing 等同步到电脑或手机上的 Obsidian。编辑 `~/.agents/AGENTS.md` 来告诉 AI 关于你自己和你的规则；Agent Skills 放在 `~/.agents/skills/`。

## 命令

```text
./devdeck.sh setup              创建 .env 和文件夹
./devdeck.sh up                 构建并启动
./devdeck.sh down               停止（已部署的应用继续运行）
./devdeck.sh status             容器、安装进度、URL
./devdeck.sh allow <ip> [名称]  允许设备            ./devdeck.sh disallow <ip>
./devdeck.sh devices            列出已允许的设备
./devdeck.sh logs [服务]        查看日志（devbox、deployer、devdeck-ts、admin-ts）
./devdeck.sh shell              进入 devbox 的 shell
./devdeck.sh update             git pull、重新构建、重启
./devdeck.sh upgrade-ai         重新安装最新的 AI CLI
```

## 服务器上的文件

```text
.env                 设置和你的 Tailscale 密钥（不要给别人看）
config/notify.json   通知设置（由管理页面写入）
config/ai.json       opencode 的 AI 连接及其 API 密钥（由管理页面写入）
config/devbox/allowed-devices
data/home/           devbox 的主目录：项目、knowledge、AI 的登录信息和设置
data/apps/<应用>/    已部署应用的配置、data/ 和 secrets.env
data/builds/         通过 publish-build 发送的文件
data/ts/             devdeck 和管理页面的 Tailscale 状态
```

请备份 `data/`（至少包括 `data/home/knowledge`、`data/apps/*/data` 以及项目中尚未推送的工作）。

## 故障排除

- **页面打不开**：你的设备连上 tailnet 了吗？`./devdeck.sh logs devdeck-ts` 可以查看设备是否已登录。另请确认已启用 MagicDNS 和 HTTPS 证书。
- **“此设备尚未获得许可”**：在服务器上运行页面中显示的命令。
- **缺少某个 AI 工具**：首页会显示安装进度；`./devdeck.sh logs devbox` 会显示错误。运行 `./devdeck.sh upgrade-ai` 重试。
- **部署时出现认证错误**：`.env` 中的 auth key 可能已过期。创建新的密钥写入 `.env`，然后运行 `./devdeck.sh up`。
- **网络与家庭局域网冲突**：修改 `.env` 中的子网，然后再次运行 `sudo ./host/firewall.sh install` 和 `./devdeck.sh up`。
- **opencode 中没有模型**：在管理页面添加连接，并在那里点击 **测试**。如果是 Ollama，请检查那台电脑上的 `OLLAMA_HOST`
  和防火墙。然后在首页重新选择 opencode（列表会刷新）。
- **opencode 因 “Response still truncated” 或上下文错误而停止**：管理页面中的上下文长度大于模型服务器实际使用的值。
  把两者设为相同的值，然后开始新的会话。
- **删除应用后**，如果不再需要，请在 Tailscale 管理后台删除对应的设备。

## 许可证

GPL-3.0-or-later，详见 [LICENSE](LICENSE)。随附的 xterm.js（`devbox/app/static/vendor/`）采用 MIT 许可证。

devdeck 与 Anthropic、OpenAI、Google 和 Tailscale 均无关联。
