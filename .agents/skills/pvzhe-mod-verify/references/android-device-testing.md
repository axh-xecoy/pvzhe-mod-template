# 安卓真机安装与验证

仅在玩家明确要求安卓真机验证时使用。输入为目标设备、已知来源的游戏安装包信息和本次构建的 `.pmod`。输出记录设备、游戏版本与包名、安装途径、包摘要、加载日志和实际触摸结果。PC 侧仍按 [README](../../../../README.md#安装与运行) 操作。

**证据范围**　[社区 PR #2](https://github.com/axh-xecoy/pvzhe-mod-template/pull/2) 的贡献者在 Android 16、游戏 0.32.0.0 的自行重签调试包上验证过 `run-as`、Base64 传输、逐包核对与备份。原投稿说明中的调试标志来源已由作者在后续提交更正。这些记录不能证明官方包可调试，也不能证明 0.35 安卓版能运行 Windows 版所构建的 DLL。

## 先确认设备与权限

1. 玩家授权调试后，用 Android SDK Platform-Tools 的 `adb devices -l` 确认设备。多台设备时全程指定序列号。记录游戏显示版本、包名、安装来源和是否为隔离测试资料。
2. 普通发行版优先核对游戏实际提供的导入或管理入口。没有可用入口且不能访问测试目录时，报告阻塞，保留 PC 侧验收结果。不要为装 Mod 改签、注入、卸载游戏或清除应用数据。切换签名会影响更新，卸载可能丢失存档和设置。参见 [Android 签名](https://developer.android.com/studio/publish/app-signing) 与 [应用专属存储](https://developer.android.com/training/data-storage/app-specific)。
3. 仅针对已有的、授权调试的测试包，先做只读探测。下面以 PowerShell 为例，包名和序列号需按实机替换。逐行执行，任何一步失败都先停止，不能把权限不足当成目录不存在。

```powershell
$serial = '<设备序列号>'
$pkg = '<已核对的测试包名>'
if ($pkg -cnotmatch '^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$') { throw '请核对包名' }
adb -s $serial shell run-as $pkg pwd
adb -s $serial shell run-as $pkg ls -la files
adb -s $serial shell run-as $pkg ls -la files/Mods
```

若出现 `package not debuggable`，该通路不可用。不要根据包名或单个标志推断所有版本均可访问。参见 [Android 调试标志](https://developer.android.com/privacy-and-security/risks/android-debuggable)。

社区样本包名为 `xvwugame.PlantsVsZombies`，在应用私有目录的 `files/` 下找到 `Mods/`、`Csharp/`、`ModSettings/`、`ModsCache/` 和 `logs/`。以目标包的实际目录与本次日志确认 `user://`。不要写死用户编号、外部存储路径或要求新存档一定已有 `save.res`。

## 传输与验收

- 先在本机执行 `python tools/mod.py check`，核对包内 `mod.json` 的 ID。用 `Get-FileHash -Algorithm SHA256 -LiteralPath dist/hello-world.pmod` 核对产物与 `dist/build-info.json` 的 `packageSha256`。检查设备旧包，避免同 ID 多份。
- 仅在独立测试环境操作。更新前保留可还原的旧包及相关设置。备份 `Mods/` 和 `ModSettings/` 不包含 `Csharp/` 中的存档。
- 游戏退出后再写测试目录。下面是**全新安装**的传输示例，前提为已确认目标 ID 不存在、设备支持 `base64`、`sha256sum` 和 `mv -n`。使用 ASCII 临时名，避免远端 shell 拆开带空格的文件名。贡献者曾遇到二进制截断，Base64 是一种兼容办法。以下 Python 示例针对默认 Hello World，需填入上一步核实的序列号和包名。命令由模板整理，未在本轮真机执行。

```python
import base64, hashlib, re, subprocess, uuid
from pathlib import Path

serial = "<设备序列号>"
pkg = "<已核对的测试包名>"
if not re.fullmatch(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)+", pkg, re.ASCII):
    raise ValueError("请核对包名")
data = Path("dist/hello-world.pmod").read_bytes()
dest = "files/Mods/hello-world.pmod"
tmp = f"files/Mods/{uuid.uuid4().hex}.part"

def device(command, payload=None):
    args = ["adb", "-s", serial, "shell", "-T", f"run-as {pkg} sh -c '{command}'"]
    return subprocess.run(args, input=payload, check=True, stdout=subprocess.PIPE).stdout

print("本次暂存文件", tmp)
device(f"base64 -d > {tmp}", base64.b64encode(data))
checksum = device(f"sha256sum {tmp}").split()
if not checksum or checksum[0].decode().lower() != hashlib.sha256(data).hexdigest():
    raise RuntimeError("摘要不符，停止安装")
device(f"test ! -e {dest} && mv -n {tmp} {dest} && test ! -e {tmp}")
```

- 安装失败时保留诊断，只处理本次已确认的暂存文件。保留 `enabled_mods.json`、启动日志、回滚记录和其他 Mod 缓存。不要把清缓存当作常规安装步骤。
- 在游戏内启用并重启。读取本次 `files/logs/godot.log`，核对 package applied、目标 ID、入口及 DLL 摘要。验证触摸、切场景、重启和禁用恢复。传输一致、实际加载、触摸可用分别报告。取证前避开私人画面，日志留在本地。更多命令见 [ADB 文档](https://developer.android.com/tools/adb)。
