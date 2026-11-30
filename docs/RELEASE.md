# 发版流程（维护者手册）

> 一句话版：**改完 → 自检 → 推 main → 说个版本号打 tag → Actions 自动出三资产 → 按清单验收。**
> 你说"release"时，助手执行的就是下面这套。

## 0. 前置条件

| 检查项 | 命令 | 期望 |
|---|---|---|
| 工作区干净 | `git status` | 无未提交内容 |
| 代码最新 | `git pull origin main` | Already up to date |
| 自检通过 | `py reminder.py --test` | `自检通过 ✓`（6 场景 + 真实通知） |

## 1. 定版本号（语义化）

| 改动内容 | 版本 | 示例 |
|---|---|---|
| 新功能（如"自动开会检测"） | 次版本 +1 | `v1.2.0 → v1.3.0` |
| bug 修复 / 文案 / 小调 | 修订号 +1 | `v1.3.0 → v1.3.1` |
| 破坏性改动（配置结构不兼容） | 主版本 +1 | `v1.x → v2.0.0` |

拿不准就问助手："这批改动算什么版本？"

## 2. 发版（两条命令）

```bat
git tag v1.3.0
git push origin main
git push origin v1.3.0
```

push tag 即触发 GitHub Actions（`.github/workflows/release.yml`），全程无需本地打包。

## 3. Actions 自动做的事

在 **Windows 云端 runner** 上依次执行：

1. checkout 该 tag 的仓库文件（`config.json` 不在仓库，天然不会泄漏）
2. `pip install` → **PyInstaller** 打出 `dist/StandupReminder.exe`（单文件、带图标、--noconsole）
3. **Inno Setup** 打出 `installer/StandupReminder-Setup-x.x.x-win.exe`（向导可选安装目录/桌面快捷方式/开机自启）
4. 打出源码包 `standup-reminder-vx.y.z-win.zip`
5. 创建 Release 并上传三资产 + 自动生成变更日志（commit 列表）

## 4. 验收清单

```bat
gh run watch                              :: 跟踪构建（或 Actions 页面看）
gh release view v1.3.0 --json assets --jq ".assets[].name"
```

- [ ] Actions 结论 `success`（构建约 1~3 分钟）
- [ ] Release 有 **3 个资产**：`…Setup-…-win.exe`、`StandupReminder.exe`、`…-win.zip`
- [ ] 源码包里**没有 `config.json`**（工作流已内置校验，出现即构建失败）
- [ ] 下载 exe 双击能跑（顺手体验 SmartScreen 流程）

## 5. 手动重建某个版本

Actions 页面 → **Release** 工作流 → *Run workflow* → 填 tag（如 `v1.3.0`）→ 运行。
或命令行：`gh workflow run release.yml -f tag=v1.3.0`
（会从该 tag 重新打包并更新对应 Release 的附件。）

## 6. 发错版本了怎么撤

```bat
gh release delete v1.3.0 --yes        :: 删 Release 与附件
git push origin :refs/tags/v1.3.0     :: 删远端 tag
git tag -d v1.3.0                     :: 删本地 tag
```

修复问题后重新打同一个 tag 即可重发。

## 7. 红线

- `config.json`（webhook key / tailnet 域名）**永不入库、永不进发布包**——`.gitignore` 与工作流双重拦截
- 只从 `main`（或已验证的 tag）发版，不从未测试的分支发
- 发版前跑一次 `py reminder.py --test`，绿了再打 tag
