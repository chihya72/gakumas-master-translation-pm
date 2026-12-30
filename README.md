# Gakumas Master Translation Enhanced

> 基于 [gakumas-master-translation](https://github.com/imas-tools/gakumas-master-translation) 的增强版翻译工具集

**主要改进**：
- ✅ Special Mapping 特殊映射系统
- ✅ 智能冲突解决机制  
- ✅ 游戏更新变化检测
- ✅ 自动化翻译应用系统
- ✅ 增强的工作流程管理

简体中文 | [改进详情](IMPROVEMENTS_SUMMARY.md)

---

## 🚀 快速开始

### 必备环境
- Python 3.6+
- 调序检查与气泡编辑窗口使用 PySide6，可在运行合并脚本的 Python 环境中执行 `python -m pip install PySide6`。
- Git
- GitHub Actions 自动生成 YAML；本地拉取后运行脚本转换 JSON。
- Make (Windows用户可使用 `winget install GnuWin32.Make`)

### 推荐工作流程
```bash
# 1. 备份当前状态（非首次使用）
make backup

# 2. 获取 Actions 已生成的最新 YAML，再在本地转换 JSON
python scripts/update_master_data.py

# 3. 生成待翻译内容
make gen-todo

# 4. 翻译内容（详见下方说明）

# 5. 智能合并到最终文件
make merge
```

---

## 📁 目录结构

```
gakumas-master-translation-pm/
├── data/                          # 🎯 最终翻译文件（插件使用）
├── gakumasu-diff/                 # 📦 原始游戏数据
├── special_mapping/               # ⭐ 特殊映射系统
│   ├── README.md                  #    详细说明文档
│   ├── ProduceItem/               #    按数据类型分类
│   │   └── pitem_01-2-096-0.json #    具体特例文件
│   └── [其他数据类型]/
├── pretranslate_todo/             # 🔄 翻译工作区
│   ├── todo/                      #    待翻译文件
│   │   ├── [JSON文件]             #    新增内容
│   │   └── changed/               #    变化内容(CSV格式)
│   ├── temp_key_cn/               #    中文键值对缓存
│   ├── temp_key_jp/               #    日文键值对缓存  
│   ├── temp_key_jp_old/           #    备份目录
│   ├── jp_cn/                     #    通用日中映射
│   ├── conflicts/                 #    冲突报告
│   ├── merged/                    #    合并结果
│   └── jp_changes_log_*.txt       #    变化检测日志
└── scripts/                       # 🛠️ 工具脚本
```

---

## 🔧 命令详解

### make backup
**功能**：备份当前翻译状态  
**说明**：将 `temp_key_jp/` 备份到 `temp_key_jp_old/`，为变化检测提供基础
```bash
make backup
```

### make update  
**功能**：拉取本仓库最新 YAML，再调用现有脚本转换 JSON
**说明**：游戏 YAML 由本仓库 `Independent master data update` Actions 每小时独立检测、下载和解密，
不再依赖远端 gakumasu-diff 推送。启用方法见 [独立同步说明](tools/campus/README.md)。
Actions 将原始 YAML 直接提交到本仓库的 `gakumasu-diff/orig`，
无需额外下载或复制。`scripts/update_master_data.py` 先执行本仓库的
`git pull --ff-only`，成功后运行原有 `scripts/gakumasu_diff_to_json.py`，
输出 `gakumasu-diff/json`。拉取失败或转换进程返回错误时，更新脚本返回非零退出码。
装有求解器工具时，日常更新脚本和 `make update` 转换成功后会执行检查。安装了三端集成工具的维护环境还会按需发布订阅。仅更新主表可运行 `python -m scripts.update_master_data --skip-solver`。
如只需取得最新 YAML，执行 `git pull --ff-only` 即可；JSON 转换仍在本机执行。
如已拉取 YAML，可直接运行 `python scripts/gakumasu_diff_to_json.py`。
```bash
make update
```

### 本地求解订阅

[GKMSMainWheel](https://github.com/chihya72/GKMSMainWheel/tree/main/solver) 维护主表编译器、搜索参数、游戏规则和通用测试。本仓库的 `scripts/solver_subscription.py` 组织对比和分发，原始输入为 `gakumasu-diff/orig` 及同目录上一级的 `master-version.txt`。中文译文不参与效果判定。

- 通过 `GKMS_CORE_ROOT` 指向公开核心。也可与 MasterTrans 平级放置 `GKMSMainWheel`。已有 Wheel 开发环境自动识别其核心子模块，`GKMS_WHEEL_ROOT` 可覆盖集成仓位置。只需生成本地包时按公开核心说明执行，无需三端工程。
- `make solver-check` 从本地 YAML 构建候选，使用相邻的 `gkms_texture_data` 作为订阅基准。命令读取公开分支和更新清单，不拉取主表、不发布。依赖 PowerShell 7、Python 3.11+ x64、numpy、PyYAML、zstandard、MSVC、Windows SDK、zlib 和 nlohmann/json，配置见公开核心说明。
- `make solver-update` 另行执行发布检查。只有本地已安装客户端测试工具、实际发行版兼容检查通过、主表与线上版本核对一致且内容有变，才会向订阅仓的 master 提交 `solver/solver-v1.json`。没有本地工具的翻译环境可以正常更新原表。
- 报告在 Wheel 的 `build/solver-update`，无三端工程时输出到公开核心的同名目录。查看 `index.html` 和 `report.json`。合并候选与原作者分别编译桌面原生库，以相同局面和预算对比。两个数据包在同一合并核心上比较。插件测试额外验证实际发行版本、选牌交互、采集和本地脱敏样例。
- 规则检查包含自动再演、强制出牌、造牌、同名实例、费用、任务、手动模式和触发顺序。适应力α按两个等级分别测试 TOPS 和非 TOPS 的回合结束除外与重洗，合成对照和实际发生的局面分开解读。缺少算法或采集能力时需要升级插件。

### make gen-todo
**功能**：生成待翻译文件（增强版）  
**说明**：检测新增内容和变化内容，输出到不同目录
```bash
make gen-todo
```
**输出**：
- `todo/` - 新增内容（JSON格式）
- `todo/changed/` - 变化内容（CSV格式）
- 变化检测日志文件

### make merge
**功能**：智能合并翻译（增强版）  
**说明**：使用四级优先级体系和智能冲突解决进行合并
```bash
make merge
```
**优先级**：`special_mapping > todo/new > jp_cn > data`

1. 先查看终端统计和冲突 CSV。需要改译文时选 `N`，修正源文件后重新运行 `make merge`。CSV 仅用于核对。
2. 选 `Y` 后，本轮有命中调序规则的拼接描述时先显示检查页。完成检查后自动进入气泡编辑。未命中时直接编辑，没有拼接描述时直接导入。
3. 编辑器默认只列本轮涉及的描述。查看修改影响并确认暂存后，选择「完成并导入」写入 `data` 并刷新调序配置。选择「取消导入」将放弃本轮气泡暂存。

当 `new` 与同表普通译文不同时，合并工具会按完整键暂存可定位的新增或变更用例。只有一个用例且旧译与普通译文一致时，也会将新译暂存为特例。已有特殊映射优先保留。同文有多个旧用例且无法定位时，旧译会保留，冲突 CSV 会标出对应的键。可在气泡编辑器中为指定片段添加特殊映射。只修改标签或名称时，可直接在 `special_mapping` 中按完整键指定译文。

平时可从 `run_tool.pyw` 打开同一工具。独立编辑时确认保存即写入仓库。

如果某张表没有 `todo/new` 文件，合并时也会检查是否有可以完全沿用现有译文的新增描述。只有导出的日中键与当前数据对齐、旧记录可原样保留、所有新增键都有同表译文或特殊映射时，才会列入本轮预览。缺少译文时仍须处理对应的 Todo。请在终端确认本轮包含的表，再选 `Y`。

### 气泡调序与修改范围

进入「调序规则」后，选择修改范围，再点「查看修改影响」。切换范围会保留草稿。普通翻译和特殊映射沿用各自的生效范围。

| 范围 | 调整对象 |
|---|---|
| 仅当前描述（默认） | 当前表、完整主键、描述字段和本次选中的匹配位置 |
| 仅当前条目 | 当前表中同一条目 ID 的匹配，包含不同等级和描述字段 |
| 仅当前表 | 当前表内使用该规则的匹配 |
| 修改共用规则 | 共用该规则的匹配，可能跨表或包含不同数字 |

局部例外优先于共用规则，优先顺序为描述、条目、表、共用。扩大已选例外的范围时会合并该例外，保留其他更具体的规则。确认前可在影响列表查看每组实际变化。

编辑器把共用模板和局部例外保存到 `description_rules.json`。新描述仍可通过日文模板和 `{N}` 匹配，在检查页核对套用前后的文字。仅修改某一处时，工具会保存该段日文。上游插入片段后，编译器会尝试重新定位，位置有歧义时会提示并跳过该例外。

如果某处不适合已有模板，在「调序规则」中选中该处的气泡，点「此处不套用」并核对影响。只会停用这一处，同句其他命中保留。需要重新使用当前模板时，选中原来的片段并点「恢复套用」。

合并后自动生成 `gakumas-local/local-files/descriptionOrder.json`，也可用 `make description-rules` 单独刷新。文件中每处匹配各有一条执行规则。来源包括表名、行主键、描述字段和原片段下标。例如卡片以 `id` 和 `upgradeCount` 一起区分等级。请维护模板和例外，手改生成文件会在下次生成时被覆盖。

来源定位需要支持该功能的插件。新版仍可读取旧格式。使用新格式时，插件检查片段来源和内容，保留原始动态对象和引用。来源缺失、位置不连续或原文片段已被游戏改写时，保留该处游戏传入的内容。正式配置关闭详细日志。调试时可临时将 `description_rules.json` 的 `trace` 设为 `true` 后重新生成配置，在日志中核对 `rules=`、`owners=` 和显示、测高、引用各自的 `source[...]`。

---

## 📝 翻译流程详解

### 1. 新增内容翻译
编辑 `pretranslate_todo/todo/` 中的JSON文件：
```json
{
  "日文原文1": "中文翻译1",
  "日文原文2": "中文翻译2"
}
```
完成后移动到 `todo/new/` 并重命名为 `文件名_translated.json`

### 2. 变化内容翻译
编辑 `pretranslate_todo/todo/changed/` 中的CSV文件：
```csv
旧值,新值,旧翻译,新翻译
トラブルカードカードを除去,トラブルカードカードカードを削除,干扰卡会除去,干扰卡会删除
```
在第4列（新翻译）填入更新后的翻译

---

## ⭐ 特殊映射系统

### 使用场景
解决上下文相关的翻译歧义问题，如：
- 日文助词"を"：大多数情况翻译为"会"，特定语境翻译为"向"

### 创建特例
1. 在 `special_mapping/数据类型/` 目录下创建 `条目ID.json`
2. 文件格式：
```json
{
  "pitem_01-2-096-0|...|produceDescriptions[3].text": "向",
  "pitem_01-2-096-0|...|name": "复活琴音的棒冰"
}
```

### 特例优先级
特殊映射享有**最高优先级**，不参与冲突检测，确保特定条目的翻译完全按照特例执行。

---

## 🔍 高级功能

### 智能冲突解决
系统自动检测翻译冲突模式：
- 当 `jp_cn翻译 == data翻译 != todo/new翻译` 时
- 自动判断jp_cn/data为通用翻译，todo/new为特例
- 智能选择合适的翻译策略

### 变化检测系统
- **新增检测**：识别完全新的游戏内容
- **变化检测**：识别已有内容的原文变化
- **结构化记录**：CSV格式便于批量处理

### 冲突报告
合并完成后查看 `pretranslate_todo/conflicts/` 目录：
- 详细的冲突分析
- 翻译来源统计
- 处理建议

---

## 📊 脚本工具

### pretranslate_process.py（增强版）
```bash
python scripts/pretranslate_process.py [选项]

选项：
  --backup       备份当前temp_key_jp
  --gen_todo     生成待翻译文件
  --merge        合并翻译

交互模式：
  1. 全部导出转为待翻译文件
  2. 对比更新并生成todo文件  
  3. 翻译文件(jp: cn)转回key-value json
  4. 将翻译后的todo文件合并回插件json
  5. 备份当前temp_key_jp
  6. 应用changed文件夹中的新翻译
```

### incremental_merge.py（新增）
```bash
python scripts/incremental_merge.py

功能：
- 特殊映射系统处理
- 智能冲突解决
- 详细统计报告
- 冲突分析和建议
```

---

## 🔧 故障排除

### 常见问题

**Q: make update报错括号问题**  
A: 在错误提示的第32万行附近找到"text: 	（"，删除括号前的异常全角空格

**Q: 变化检测功能无法使用**  
A: 确保先执行 `make backup` 创建备份目录

**Q: 翻译冲突如何处理**  
A: 查看 `conflicts/` 目录的报告，系统已自动智能解决大部分冲突

**Q: 特殊映射不生效**  
A: 检查文件路径和JSON格式，确保条目ID匹配正确

### 获取帮助
- 查看详细日志文件了解处理过程
- 检查 `conflicts/` 目录获取冲突分析
- 参考相关文档获取更多信息

---

## 🏆 项目特点

### 相比原版的优势
- **专业化**：从基础工具升级为专业翻译管理系统
- **智能化**：自动冲突解决和变化检测
- **结构化**：完整的版本管理和状态跟踪
- **可扩展**：支持特殊映射和自定义翻译策略

### 适用场景
- 游戏本地化翻译项目
- 多人协作翻译工作
- 需要版本跟踪的翻译项目
- 有特殊翻译需求的内容管理

---

*基于 [gakumas-master-translation](https://github.com/imas-tools/gakumas-master-translation) 开发*  
*Enhanced by: chihya72*  
*Last Updated: 2025年10月11日*
