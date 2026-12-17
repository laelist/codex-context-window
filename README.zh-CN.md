# Codex 上下文开关

[English](README.md) · [下载 Windows x64 程序](https://github.com/laelist/codex-context-window/releases/latest/download/CodexContextWindow-windows-x64.exe) · [历史版本与校验值](https://github.com/laelist/codex-context-window/releases)

一个独立开发的 Codex 桌面小工具。可以切换全局上下文窗口，核对旧对话实际使用的窗口，并按自己的使用习惯估算剩余额度还能完成多少次请求和任务。界面支持简体中文和英语。

![模拟数据演示的中文界面](docs/chinese.png)

*截图使用合成数据。各模型的可用性、费率及套餐限制可能变化。*

> **从 Windows v1.0.0 升级时请手动下载一次。** 旧版程序无法初始化 HTTPS，请先退出旧版，再[下载最新版](https://github.com/laelist/codex-context-window/releases/latest/download/CodexContextWindow-windows-x64.exe)，核对校验值后替换原 EXE。从 v1.0.1 起即可通过标题栏检查更新。

## 使用方法

1. 先安装并登录 Codex。小工具通过本机 `codex app-server` 读取和保存配置。它只影响共用该配置的 Codex 客户端，ChatGPT 桌面端不受影响。
2. 将免安装 EXE 放在有写入权限的文件夹，核对发布页的 SHA-256 后直接打开。程序未做代码签名，无需管理员权限。如果系统提示缺少 MSVC 运行库，请安装 [微软 Visual C++ x64 运行库](https://aka.ms/vs/17/release/vc_redist.x64.exe)。
3. 首次启动按系统语言显示。点击标题栏的 **English** 或 **中文** 即可切换，重开后沿用上次选择。切换语言会重建界面，未保存的试算会重置。
4. 选择 **模型默认**、**500K**、**800K** 或自定义窗口。选“模型默认”会移除 `config.toml` 中的全局 `model_context_window` 覆盖值。各模型仍受自身上限约束。模型列表跟随本地目录更新，新模型的费率可能需要另行补充。
5. 在需要核对的对话中发起一次新请求，选中该对话并点 **刷新实测**。旧记录可能仍显示之前的窗口。“已保存”只表示配置已写入。若新请求仍沿用旧值，可重启 Codex 后再次核对。

## 如何理解剩余用量

- 左侧 **套餐额度** 展示套餐信息。右侧 **模型与额度** 用于比较和试算，点选表格不会更改当前模型。
- 一次请求指一次模型调用。一次任务按已完成的一轮交互统计，包含能关联到这一轮的子代理。持续对话可能包含很多轮。表内每种用法都独立使用同一份余额，不能相加。
- 按模型、窗口和思考强度分别取样。近 7 天匹配请求不足 20 次时，依次参考近 30 天和可用的更早历史。借用其他样本时会标明来源。可用参考样本仍不足 20 次时，不自动显示剩余请求和 token 数。手动试算和按完整任务估计的轮数各自判断。
- 模型倍率以 6.3 Astra 为 1×。套餐对比使用单独的基线。缓存、输出、推理开销、长输入、套餐限制和历史完整性都会影响结果。请结合预测范围和样本量判断，实际额度和费用以账号和账单为准。
- [内置费率](scripts/rates.json) 是版本快照。可按其中的 `standard` 结构，在 `$CODEX_HOME/context-rates.json` 中为指定模型覆盖费率。

## 隐私和更新

默认使用 `~/.codex`，也支持 `CODEX_HOME`。小工具在本机读取模型信息、对话标题、会话事件和用量，并通过 Codex 查询账号和额度。Codex 可能会访问其服务。用量摘要缓存在 Codex 目录下的 `cache/context-window`，界面偏好保存在本地应用数据目录的 `CodexContextWindow` 文件夹。请勿公开自己的缓存或含真实账号和对话的截图。

点击标题栏 **检查更新** 才会查询 GitHub 最新稳定版。检查和下载不会向 GitHub 发送对话、配置、账号凭据或用量数据。确认后，Windows 版会验证下载地址、文件名、大小、GitHub 提供的 SHA-256 及程序内置版本，随后在同目录备份旧版并重启。校验依赖 GitHub 发布账号的安全，无法替代独立的代码签名。

备份名为 `原文件名.v版本号.bak`，已有同名备份会阻止覆盖。从 v1.0.2 自带的更新器起，若启动失败或新进程在前 5 秒内退出，程序会尝试恢复旧版。检查期间请保留新窗口。若之后才发生故障，可关闭程序，将备份改回原 EXE 名称。源码运行时只会提示前往发布页手动更新。

## 从源码运行

建议使用 Python 3.12 虚拟环境。预编译程序适用于 Windows x64。Ubuntu 源码运行需要桌面环境和 Codex CLI，本版本仅在 Windows 上完成实测。

```sh
python -m pip install -r requirements.txt
python scripts/window_tool.pyw
```

日常改动通过拉取请求合入 `develop`，正式发布前再合入 `main`。两个分支都要求 Windows 测试和打包检查通过。自动测试使用模拟数据，不会自动发布版本。

测试和构建命令见 [英文说明](README.md#tests-and-windows-build)。程序生成在 `dist/CodexContextWindow-windows-x64.exe`。

## 开源协议

项目原创代码和资源采用 [MIT 协议](LICENSE)。Windows 版包含采用 LGPLv3 的 Qt、PySide6 和 Shiboken，详见[第三方许可、对应源码和替换库说明](THIRD_PARTY_NOTICES.md)。项目由社区独立开发，与 OpenAI 无隶属关系。
