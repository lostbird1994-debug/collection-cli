# 朝花夕拾 CLI（zhs）

「朝花夕拾」macOS App 的命令行工具：在终端里搜索、查看、导入、整理收藏与笔记，也可作为 Agent 的调用入口（全部命令支持 `--json`）。

`zhs` 是一个单文件 Python 脚本，零第三方依赖，只通过本机 App 的 HTTPS API 操作资料库，不直接读写数据库、不联网、无遥测。运行前需要本机「朝花夕拾」App 处于打开状态。

## 安装

一行安装到 `~/.local/bin/zhs`（需要 `python3`，macOS 自带或从 python.org 安装）：

```bash
mkdir -p ~/.local/bin && curl -fsSL https://github.com/lostbird1994-debug/collection-cli/archive/refs/heads/main.tar.gz | tar -xzO collection-cli-main/zhs.py > ~/.local/bin/zhs && chmod +x ~/.local/bin/zhs
```

也可以先克隆本仓库，再执行仓库里的安装脚本：

```bash
git clone https://github.com/lostbird1994-debug/collection-cli.git
cd collection-cli && sh install.sh
```

如果 `~/.local/bin` 不在 `PATH` 里，把下面这行加到 `~/.zshrc` 后重开终端：

```bash
export PATH="$HOME/.local/bin:$PATH"
```

验证：

```bash
zhs --version
zhs status
```

## 常用命令

```bash
zhs status                          # 后端状态、版本、收藏数
zhs search 关键词 --limit 20        # 统一搜索（收藏 / 笔记 / 主题）
zhs list --tag 读书 --limit 20      # 按标签列收藏；--theme / --query / --deleted
zhs show <id>                       # 查看详情（支持 ID 前缀）
zhs open <id>                       # 在 App 中打开（collection://entry/<id>）
zhs add "分享文案或链接"             # 导入链接，自动识别 xhs/bilibili/wechat/douyin...
zhs import ./a.md ./b.pdf           # 导入本地文件（每个文件各建一条收藏，不合并）
zhs post ./1.jpg ./2.png --title 标题 --content 正文 --tag 旅行  # 多张图片/视频合并成一条原创帖
zhs memo list                       # 列出笔记
zhs memo add "想法" --tag 复盘 --ref <id>
zhs memo edit <id> --content "..."
zhs tag add <id[,id]> 标签1 标签2    # 加标签（tag remove 为移除）
zhs pin <id> [--off]                # 置顶 / 取消置顶
zhs gallery on <id>                 # 加入 / 移出图库
zhs trash <id>                      # 移入回收站（可 restore / undo）
zhs restore <id>
zhs delete <id> -y                  # 永久删除（不带 -y 只显示影响范围并退出 2）
zhs empty-trash -y
zhs undo <action_id>                # 撤销最近一次可撤销操作
zhs inbox [--limit 20]              # 查看导入 / 下载队列
zhs inbox retry <id>                # 重试失败任务
zhs themes                          # 查看主题和标签
zhs capabilities                    # 后端给 Agent 的能力清单
zhs api GET /api/health             # 万能透传任意接口；--data '{...}' 或 --data @file.json
```

所有命令加 `--json` 输出原始 JSON。

## 连接与版本

- 默认连内测版 `internal`：`https://127.0.0.1:48180`。
- 其他版本：`--edition preview|test|user`（端口 48182 / 48183 / 48184），或 `--port 48180`。
- CA 证书自动按版本从 `~/Library/Application Support/<版本目录>/https/identity.json` 推导；也可用 `--ca`、`--identity-dir` 或环境变量 `ZHS_PORT`、`ZHS_EDITION`、`ZHS_CA`、`ZHS_IDENTITY_DIR` 覆盖。
- 退出码：`0` 成功，`1` 接口/运行错误，`2` 需要确认（危险操作没带 `-y`）。

## 安全说明

- 只访问 `127.0.0.1` 本机后端，不向外发数据。
- 永久删除、清空回收站必须显式加 `-y`；不加时只打印受影响条目并退出。
- 写操作自带幂等键，重试不会重复执行；可撤销操作可用 `zhs undo` 回退。

## 给 Agent 的说明

仓库根目录的 [`AGENTS.md`](AGENTS.md) 写了 Agent 调用本工具时的约定（优先 `--json`、破坏性操作先征得用户同意等）。

## 开发与测试

```bash
python3 -m unittest discover -p 'test_*.py' -v
```

源码主副本位于私有主仓库的 `cli/` 目录，本仓库是面向公开发布与安装的快照。
未声明开源协议（默认保留所有权利），如需对外授权请先补充 LICENSE。
