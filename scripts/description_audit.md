# Master 描述核对工具

在仓库根目录用 PowerShell 7 和 Python 3.10 或更高版本运行。工具使用 Python 标准库，不依赖游戏、汉化插件或网络。现有 make、Todo、合并脚本不会调用它。

```powershell
[string[]]$arguments = @('-B', '-X', 'utf8', 'scripts\description_audit.py')
& python @arguments
if ($LASTEXITCODE -ne 0) { throw '生成报告失败' }
```

默认写入已有的 `logs\description_audit.html`。重新生成会覆盖这份报告。可以在参数数组末尾追加 `'--output', 'D:\GIT\gakumas-master-translation-pm\logs\检查结果.html'`，父目录需要存在。只看统计时追加 `'--summary'`。脚本旁的同名 HTML 是源模板，请打开生成的报告。

## 怎么复查

1. 用近期版本的 Edge 或 Chrome 打开生成的独立 HTML。页面在本机解压数据，可以离线查阅。
2. 先看「待复查」。切换到「显示覆盖」可以对照「迷你白板」和「雪酪芝士桃桃」的日文、中文字段拼接和游戏预估取词。
3. 要查任意描述，请切换到「全部描述」，输入卡名、ID、日文、中文或标签名。多个关键词用空格隔开。取消「合并同句式」可逐个查看不同强化等级、效果和自定义描述。
4. 展开片段表，查看真实类型、引用、中文、普通翻译差异、特殊映射和试算结果。复制长键后可在 temp_key_jp、temp_key_cn 或 special_mapping 中定位。空文本和换行有时没有对应的导出键。
5. 「句式试算」按原日文结构识别生成、指定张数生成和补足手牌，演算现行中文措辞。「其他特例」列出未由这三种句式准确复现的特殊映射所在描述。试算不修改文件。
6. 数据更新后重新生成报告。报告是生成当时的快照。仅在 JP-CN 中改过的内容可能显示为「映射差异」，中文整句仍以 data 为准。

## 检查范围

- 从 `gakumasu-diff\json` 和 `data` 中识别含 ProduceDescriptionType 的表，按顶层主键、数组名和下标配对。包括自定义描述及 examMissionProduceDescriptions。表、主键或结构无法对齐时在页首列出提示，避免拿错位的片段拼句。
- 拼接按实际片段类型进行。长键沿用导出脚本的第 0 项规则，只用于定位。原始 YAML 的空行块标量按主键和数组类型序列恢复。检查数字时比较整组数字及其出现次数，允许跨片段前移。数字对调、数量相同但关联对象错误等情况仍需人工核对。
- 语序和动作检查覆盖部分常见模式。标签提示区分原文已有问题与译文变化。相同日文全文的不同译文可能出于语境需要，所有提示都需人工判断。关联统计里一个描述数组算一条，一个数组可能包含多个特殊键或提示。
- 预估取词依据已有的标签和效果表，试镜模式只演算能识别的标签和效果替换。数值、换行、图标、颜色、运行时可见性和点击说明仍需实机确认。工具不启动游戏。

## 回归测试

```powershell
[string[]]$arguments = @('-B', '-X', 'utf8', '-m', 'unittest', 'scripts.test_description_audit', '-v')
& python @arguments
if ($LASTEXITCODE -ne 0) { throw '描述检查测试失败' }
```
