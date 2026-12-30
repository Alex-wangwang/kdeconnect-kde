# Windows 自用中文安装包

固定 KDE Connect `v26.12.0`，仅修改 Windows GUI 的语言默认值：未设置 `LANGUAGE` 时使用 `zh_CN`，保留 Qt 能识别为已设置的显式语言值，其他平台不变。空环境变量在 Windows、父进程和 Qt 之间的传递有实现差异；目前不保证空值能够作为显式覆盖方式。不会向上游推送或提交 PR、Issue、评论。

## GitHub Actions

将以下小型构建载荷放入自己的 fork 分支：`.github/workflows/windows-zh-cn.yml`、`.gitattributes`、`tools/Build-WindowsPackage.ps1`、`tools/verify_source.py`、`source-manifest.json`、`patches/windows-default-zh-cn.patch`。无需上传解压后的源码或归档。向 `self-use/windows-zh-cn-26.12.0` 分支推送会自动运行 **Windows zh_CN private build**；工作流同时保留手动触发入口（GitHub 要求默认分支已有工作流才能显示手动入口）。完成后从该次运行的 Artifacts 下载 EXE、SHA-256 和验证日志。工作流只有 `contents: read` 权限，不发布 Release，不写入上游。

工作流明确使用 `windows-2022` 和 Python 3.12。官方 Craft bootstrap 当前默认 MSVC 2022 x64；Craft 及蓝图由官方滚动 master 提供，源码构建固定为本项目的 v26.12.0，工具链依赖并非完全可复现锁定。日志保存下载的 bootstrap 及其 SHA-256。首次运行需要下载 Qt、KDE Frameworks、OpenSSL、D-Bus 和 NSIS 等较大依赖，缓存缺失时耗时和磁盘占用明显增加；发生失败应以构建日志为准，不能把 workflow 文件存在视为安装包已构建成功。

## 本地已有 Craft 环境

从独立 PowerShell 进程执行，避免 Craft 对当前终端进程环境的修改影响其他任务：

```powershell
pwsh -NoProfile -File ./tools/Build-WindowsPackage.ps1 -CraftRoot C:/CraftRoot -CheckOnly
pwsh -NoProfile -File ./tools/Build-WindowsPackage.ps1 -CraftRoot C:/CraftRoot
```

完整准备和构建：

```powershell
pwsh -NoProfile -File ./tools/Build-WindowsPackage.ps1 -CraftRoot C:/CraftRoot -PrepareSource -Bootstrap
```

`-Bootstrap` 仅在 Craft 不存在且目标目录不存在时运行官方安装程序；不安装 Visual Studio、不修改用户或系统持久环境变量。已有 CraftRoot 必须包含 MSVC 2022 x64 可用环境；建议专用 CraftRoot，构建及 qmerge 会更新该目录中的 KDE Connect。`-CheckOnly` 检查固定源码、补丁、中文资源及 MSVC/Craft 存在情况，不下载依赖、不执行编译，也不保证已有依赖可用。

## 防止误构建原版

脚本校验归档 SHA-256 `c06cf3c9e2d270cf47f190168059c2afe6c70577caa7ec5c640a0ac42ae53e1d`；首次解压后应用本地补丁，调用 `verify_source.py` 比较完整归档及实际源码。依赖单独安装后，编译、安装、打包均带 `--target 26.12.0 --src-dir <本地已修复目录> --no-cache`，防止用原版二进制缓存替代修改。已存在源码不会重新解压或重复打补丁，而是必须通过验证。

补丁通过 `.gitattributes` 固定为 LF，避免 Windows checkout 改写换行。校验工具显式输出 UTF-8，构建脚本为本进程及子进程启用 Python UTF-8，避免英文 Windows 的默认控制台编码无法输出中文报告。

打包前必须在同一 zh_CN 目录存在 `kdeconnect-app.mo` 和 `kdeconnect-plugins.mo`；检查 Windows 默认的 `bin/data/locale/`，同时兼容 `share/locale/`，并输出 `translation-verification.json` 记录实际路径和 SHA-256。显式覆盖 `.craft.ini` 的 Appx 选择，使用 `NullsoftInstallerPackager` 输出离线 EXE。产物保存在 `artifacts/windows/`，`SHA256SUMS.txt` 使用完整哈希及文件名。仍需实际安装后检查 GUI、剪贴板插件设置、显式语言覆盖及基础设备连接；当前脚本不声称这些运行验证已通过。

## 官方实现依据

- Craft CLI：<https://github.com/KDE/craft/blob/master/bin/craft.py>（`--src-dir`、`--options`、`--install-deps` 和各构建动作）。
- 本地源码选择：<https://github.com/KDE/craft/blob/master/bin/Source/MultiSource.py>、<https://github.com/KDE/craft/blob/master/bin/Source/DirSource.py>。
- 官方 bootstrap：<https://github.com/KDE/craft/blob/master/setup/CraftBootstrap.py>（`--prefix`、`--branch`、`--use-defaults`，默认 MSVC 2022）。
- KDE Connect 配方：<https://github.com/KDE/craft-blueprints-kde/blob/master/kde/applications/kdeconnect-kde/kdeconnect-kde.py>（KDE/Qt 依赖及 NSIS 快捷方式配置）。
- NSIS 打包实现：<https://github.com/KDE/craft/blob/master/bin/Packager/NullsoftInstallerPackager.py>。
