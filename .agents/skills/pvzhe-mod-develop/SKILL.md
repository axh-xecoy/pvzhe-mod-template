---
name: pvzhe-mod-develop
description: 基于 PVZHE 已发布程序集开发并构建最小 C# pmod，评估宿主能力复用及后续组件扩展；用于入口、资源、功能修改、打包发布及社区投稿更新关联。
---

# 开发与构建

先按 [Wiki 索引](../../../docs/wiki/README.md) 核对发行版本与摘要，再按需读取 [overview](../../../docs/wiki/0.30.0/overview.md)、[build-validation](../../../docs/wiki/0.30.0/build-validation.md)。匹配基线时沿用已确认的操作路径；仅对缺项、差异或失败点补充分析，不从零遍历游戏。静态确认和待验证内容不能冒充运行验收。

引入依赖前按[发行版限制](../../../docs/wiki/mod-review.md)检查第三方库。0.35.1 和 0.36.0 的 build/check 默认执行宿主包校验。宿主拒绝时按路径核对受限成员或资源，模板提示单独判读。发布用 `--release`，要求零提示才加 `--strict`。

玩家功能请求先经 pvzhe-mod-guide，再读具体制作 Skill；本 Skill 负责共同编译/打包流程。默认最小模板是开发起点，FeatureLab 是可选参考，只取需求所需实现，不默认加入其按钮、统计、规则和关卡。只有构建该示例时命令加 `--example feature-lab`，输出 dist/feature-lab。

输入：发布分析结果、已澄清需求、模板。输出：满足需求的 Mod 变更、对应 pmod 与本地构建证据；自定义身份与入口需同步修改清单。

新建独立 Mod 或准备分发时读 [身份与发布规范](references/identity-and-release.md)。创建时确定合规且稳定的 ID，发布前确认用户署名/显示名称/版本；build/check 均执行基础字段校验，分发使用 `--release` 加严检查。

用户要为自己的Mod添加社区版本更新时，按[社区投稿关联](references/community-updates.md)将用户自己的投稿ID写为mod.json顶层字符串postId，并重建核对最终包；不把Mod更新关联误当成模板升级。

1. 读 README、`docs/architecture.md`、`.work/api.json`。缺少发布证据先 prepare；prepare初始化统一版本资源缓存，新增资源分析从匹配缓存开始，按需增量提取，不默认完整解包。见 [缓存与捕获](../../../docs/resource-cache-and-capture.md)。编译引用只能来自用户发布包，不引用源码工程或复制宿主实现。
2. 默认项目无需配置；确需更换项目路径/程序集时按 [项目配置](../../../docs/project-configuration.md) 使用mod-project.json，不为重命名改构建器，也不把项目选择误作自定义运行场景。最小入口为普通类 `HelloMod.Entry : IXWModRuntimeEntry`。在 `Initialize` 建立功能与订阅，通过宿主 Lifetime 管理订阅，通过 UI 挂载回调的场景作用域管理节点；`Shutdown` 释放本地引用，避免静态节点/跨场景残留。
3. 先评估宿主 Hooks、Content、Settings、Presentation、Progress 等公开能力；只有不足时才新增本地组件。需要时使用 Features/Components/Adapters 分层，不为 Hello World预建完整库。需要查类型时用HostProbe --types的methodDetails核对静态性、参数名/默认值及枚举；只知道部分名称可先--find-types。loaderErrors非空表示发现范围不完整，不能据此断言某类型不存在。引用 `res://` 必须由发布索引证实；包内相对文件不会自动加入宿主资源空间。
4. 修改 `mod/mod.json` 时核对唯一 ID、类型全名、schema/API 版本、运行时 required 策略；添加资源显式列入 `resources`。新增第三方 DLL、多程序集或 Godot 节点脚本超出当前单 DLL 构建器，需要先核对发布协议并扩展工具，不能将 bin 整包复制。
5. 执行 `python tools/mod.py build` 与 `python tools/mod.py check`。工具从明确允许名单组包；源文件、宿主 DLL、PCK 和本机报告必须留在包外。独立验收代码还须从最终DLL编译项排除；仅将测试源码留在ZIP外或不传测试参数，不等于排除了测试入口。

验证：编译无错误；入口通过发布程序集的接口/公开无参构造检查；ZIP 根部为 mod.json，入口位于 Runtime/ModAssembly.dll。工具修改还需 `python -m unittest discover -s tests -v`。构建失败显式停止运行；已有后台验收时不覆盖其共享产物，等待完成或使用真正隔离的运行快照。最后按 mod-verify 实际运行，不能以构建成功代替游戏验证。
