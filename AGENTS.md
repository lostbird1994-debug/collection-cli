# AGENTS.md — 给使用 zhs 的 Agent

`zhs` 是「朝花夕拾」macOS App 的命令行客户端。Agent 通过 shell 调用它来查询或修改用户本机的资料库。

## 安装与检查

```bash
mkdir -p ~/.local/bin && curl -fsSL https://github.com/lostbird1994-debug/collection-cli/archive/refs/heads/main.tar.gz | tar -xzO collection-cli-main/zhs.py > ~/.local/bin/zhs && chmod +x ~/.local/bin/zhs
zhs --version
zhs status --json
```

（若 `~/.local/bin` 不在 `PATH` 里，直接调用 `~/.local/bin/zhs` 或将其加入 `PATH`。）

- 需要本机「朝花夕拾」App 已打开且后端在运行；`zhs status` 失败时先请用户打开 App，不要尝试自己去改数据库或启动后端。
- 单文件源码也可直接运行：`python3 zhs.py ...`。

## 调用约定

- **机器解析一律加 `--json`**，输出即原始 JSON。
- 先读后写：不确定收藏 ID 时用 `zhs search <关键词> --json` 或 `zhs list --json` 查全 ID；`show` / `list` 的 ID 也支持唯一前缀。
- 写操作要基于用户明确意图：
  - 普通整理（加/去标签、置顶、移入回收站、记笔记）可直接做；
  - `delete`、`empty-trash` 属于永久删除，**必须先向用户确认**，不要自动加 `-y`；不加 `-y` 时命令只打印受影响条目并以退出码 2 结束，不会执行；
  - 导入链接（`add`）与导入本地文件（`import`）只在用户明确要求保存 / 下载时调用。
- 导入是异步的：`add` 返回入队任务 ID，用 `zhs inbox --json` 轮询，只有 `stage` 为 `published` 且 `published_entry_id` 有值才算真正入库，不要提前声称已保存。
- `zhs open <id>` 会在用户桌面弹出 App，仅在用户要求“打开看看”时使用。
- 失败时读取 stderr 的「错误：…」或「接口错误（HTTP xxx）」，如实转述；不要编造结果，也不要绕过 CLI 直接改数据库文件。

## 退出码

- `0` 成功
- `1` 运行错误 / 接口错误
- `2` 危险操作需要确认（补 `-y` 前先问用户）

完整命令表与参数见 [`README.md`](README.md)，`zhs <子命令> --help` 可查看单个子命令用法。
