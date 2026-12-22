# 发布前检查受限引用与官网更新

适用于游戏源码 `844938bc38`、`f8f621388d` 的规则快照。模板仍以 0.35.0 为默认发行基线。不要从版本号推断某次发行已包含这些改动。

## 在模板根目录运行

```powershell
# 已 prepare 的项目。检查失败时保留上一次成功的包
python tools/mod.py build --policy
python tools/mod.py check --policy

# 已有的可信本地包。无需 prepare、游戏源码或启动游戏
python tools/mod.py audit "dist/hello-world.pmod"
```

正式发布仍需核对真实身份，运行 `build --release --policy` 和 `check --release --policy`。普通 build/check 保留旧发行流程。即使不开启策略，清单若提供 postId 也会检查格式。

独立 audit 使用 .NET 10 SDK 构建 HostProbe，检查根清单的模板元数据、停用的必需能力、所有 DLL 和文本场景资源。它不执行包内代码。返回非零时先看包内路径、类别及成员或行号。旧包可能因模板元数据要求或可选 DLL 损坏而失败，游戏对这类包可能有不同处理。它不验证包结构完整性、依赖是否齐全或宿主 API 版本，不能替代 check 和目标发行实机验收。

## 从错误定位修改位置

游戏在导入、加载计划及实际加载阶段检查受限接口。静态引用仅说明编译产物包含该接口，不能据此推断发生过联网或安装。即使功能默认关闭，DLL 中仍可能保留引用。主 DLL 和包内依赖都要检查，改名不会消除引用。

| 看到的结果 | 怎么改 |
| --- | --- |
| 网络，如 System.Net.Http.HttpClient | 移除客户端和后台轮询，替换带联网功能的依赖。房间内玩法消息沿用 context.Network |
| 外部程序、安装更新 | 移除 Process.Start、ShellOpen、LinkButton.Uri 赋值、安装器和改写本体版本的逻辑 |
| 动态脚本、动态加载、原生调用 | 改为构建时编译并通过宿主扩展点接入。仅保留 user32.dll 的 int GetSystemMetrics(int) 或 int GetSystemMetricsForDpi(int, uint) 只读查询 |
| 资源 | 按行检查 .tscn / .tres 的网络节点、脚本、script/source 和 uri。普通文本可包含网址。非空 uri 只用 https://www.pvzhe.com/mods/ 加合法投稿 ID，不带查询参数或片段 |
| 运行时拒绝，需迁移 | 旧 NativeHttpRequest.Request / RequestRaw 返回 Unauthorized。Updates.ReportAvailableAsync / ReportUpToDateAsync 在活动会话返回 Rejected，卸载后返回 Cancelled。这类警告本身不改变退出码 |

工具给出便于定位的分类，项目数量及措辞可能与游戏不同。它只检查可识别的静态引用和文本资源，无法提供进程隔离或安全背书。只处理可信来源的包。

## 迁移自主更新

1. 删除自建检查、下载、更新弹窗和安装逻辑，从 requiredCapabilities 去掉 `update-notifications-v1` 和 `update-check-status-v1`。
2. 保持现有 id，提升 version。将自己官网投稿详情页末尾的数字写入根 mod.json，例如 `"postId": "121"`。示例仅演示格式。未投稿就省略该字段。工具无法核实归属。
3. 重建后检查最终包。宿主按投稿检查版本并生成官网链接，清单有效的已安装停用包也可收到修复提示。到目标游戏的 Mod 管理页验证检查更新、跳转及重启加载，另测房间消息和原有功能。

维护者同步新规则时请对照 XWModNetworkPolicy、XWModUpdateCheckRequest、XWModManifest 和运行时服务，更新 tools/HostProbe/PackageAudit.cs 与测试。玩家无需取得这些游戏源文件。
