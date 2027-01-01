# 自定义 C# 项目

默认仍构建 src/HelloMod/HelloMod.csproj，不要求新增配置。只改Mod显示名/ID无需重命名C#项目；确需更换项目目录或程序集名时，在模板根目录增加可提交的 mod-project.json：

```json
{
  "schemaVersion": 1,
  "project": "src/MyMod/MyMod.csproj",
  "assemblyName": "MyMod"
}
```

project是相对模板根目录的实际csproj路径，不能指向仓库外或通过链接越界。assemblyName与项目中的AssemblyName一致，不含.dll；当前配置接受ASCII字母/数字/下划线开头及后续字母/数字/下划线/点/短横线，总长1～128，拒绝宿主同名程序集。配置存在但格式/路径错误时直接失败，不静默回退默认项目。

本模板统一使用 .NET 10 SDK。先运行 `python tools/mod.py prepare`，它从游戏程序集读取 System.Runtime 主版本，生成 `.work/references/TargetFramework.props`，并在 release.json 记录 targetFramework。0.35.0、0.35.1 和 0.36.0 目标为 net10.0，旧发行 0.30–0.34 仍为 net9.0。SDK 10 编译旧发行时可能需要从 NuGet 还原 .NET 9 引用包。

迁移已有项目时，保留自己的程序集名、引用和源码。删除写死的 `<TargetFramework>net9.0</TargetFramework>`，在项目根元素内，与 PropertyGroup 同级导入以下配置（路径按项目目录调整）。

```xml
<Import Project="../../.work/references/TargetFramework.props" />
```

保持 Release 及默认输出布局 `bin/Release/<targetFramework>/<assemblyName>.dll`。自定义输出目录、多目标框架、测试配置和多程序集打包不在此配置范围；不能把它当作通用MSBuild参数转发器。项目移动后，检查csproj中 .work/references 的相对引用路径。入口类型发生变化时同步 mod/mod.json 的 runtimeEntryType。

构建命令不变：

```powershell
python tools/mod.py build
if ($LASTEXITCODE -ne 0) { throw '构建失败，停止验收' }
python tools/mod.py check
```

清单和自有资源仍在 mod/，包名仍取Mod ID，包内入口固定 Runtime/ModAssembly.dll。build-info.json记录实际项目和程序集名。配置文件不加入pmod，不改变资源允许名单或身份检查。

FeatureLab、SuperGatling与DragLayout使用各自固定项目，--example不读取该配置。自定义项目选择不等于自定义运行场景：mod.py verify及runtime_test.py的内置CLI仍只提供Hello World/FeatureLab验收；SuperGatling与DragLayout使用各自的verify.py。其他自定义功能按 [验证执行策略](../.agents/skills/pvzhe-mod-verify/references/verification-strategy.md) 定义断言，可复用runtime_test.test的显式自定义采集接口。
