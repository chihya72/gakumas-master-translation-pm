#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import json
import sys
import csv
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import import_db_json


def preview_descriptions(merged, new_keys, pending=None):
    """用户确认合并之后，先检查本轮内容，编辑完成才写入 data。"""
    from trans_tools.description_scenarios import pending_inputs

    print("\n正在检查本轮描述与现有调序规则的匹配情况…", flush=True)
    overrides, touched = pending_inputs(ROOT, merged, new_keys)
    if not touched:
        print("本轮没有需要拼接的描述，跳过调序检查和气泡编辑。")
        return
    from trans_tools.description_inspector import main as show_inspector
    return show_inspector(prepare=lambda: prepare_descriptions(overrides, touched, merged, pending))


def prepare_descriptions(overrides, touched, merged, pending=None):
    """只读全库匹配在窗口的工作线程中执行。"""
    from trans_tools.description_scenarios import inspect
    from trans_tools.bubble_workspace import Workspace

    report = inspect(ROOT, overrides, touched, extra_special=pending)
    changes = [s for s in report["scenes"] if s.get("reason")]
    matches = sum(1 for s in report["scenes"] if s["hits"] and
                  (s["key"], s["field"]) in touched.get(s["table"], ()))
    count = sum(map(len, touched.values()))
    print(f"本轮有 {count} 组拼接描述，{matches} 组命中调序规则，提示 {len(report['warnings'])} 条")
    for note in report["warnings"]:
        print("  调序提示", note)
    for s in changes[:3]:
        print(" ", s["reason"], s["table"], s["name"] or s["key"].split("|")[0], s["field"])
    session = Workspace(ROOT, report, overrides=overrides, touched=touched, merged=merged)
    if pending:
        stage_exceptions(session.files, pending)
        session.special = pending
    if matches:
        print("请先核对命中场景。完成检查或关闭检查窗口后自动进入气泡编辑器。")
    else:
        print("本轮描述未命中调序规则，直接进入气泡编辑器。")
    print("气泡编辑器中选择「完成并导入」继续，或取消本轮导入。", flush=True)
    return report, session, bool(matches)


def get_todo_new_files():
    """获取 todo/new 中的文件列表"""
    new_files_dir = "./pretranslate_todo/todo/new"
    todo_files = []
    
    if os.path.exists(new_files_dir):
        for root, dirs, files in os.walk(new_files_dir):
            for file in files:
                if file.endswith("_translated.json"):
                    json_name = file[:-16] + ".json"
                    todo_files.append(json_name)
    
    return todo_files


def pretranslated_to_kv_files_single(root_dir: str, translated_file: str, json_filename: str):
    """将单个翻译文件转换为 key-value 格式"""
    temp_output = {}
    
    with open(translated_file, 'r', encoding='utf-8') as f:
        translated_data = json.load(f)  # 日文: 中文

    orig_file = os.path.join(root_dir, json_filename)
    if os.path.exists(orig_file):
        with open(orig_file, 'r', encoding='utf-8') as f:
            orig_data = json.load(f)  # key: 日文

        for k, orig_jp in orig_data.items():
            if orig_jp in translated_data:
                temp_output[k] = translated_data[orig_jp]
    
    return temp_output


def load_special_mappings(json_filename):
    """加载special_mapping目录中的特殊映射"""
    special_mapping_dir = "./special_mapping"
    file_base_name = json_filename[:-5]  # 移除.json扩展名
    
    special_mappings = {}
    special_keys = set()  # 用于快速检查是否为特例键
    
    # 查找对应的special_mapping子目录
    category_dir = os.path.join(special_mapping_dir, file_base_name)
    if os.path.exists(category_dir):
        for special_file in os.listdir(category_dir):
            if special_file.endswith('.json'):
                special_file_path = os.path.join(category_dir, special_file)
                try:
                    with open(special_file_path, 'r', encoding='utf-8') as f:
                        special_data = json.load(f)
                        special_mappings.update(special_data)
                        # 记录特例键前缀（如pitem_01-2-096-0）
                        special_prefix = special_file[:-5]  # 移除.json
                        special_keys.add(special_prefix)
                        print(f"    📋 加载特殊映射: {special_file} ({len(special_data)} 条)")
                except Exception as e:
                    print(f"    ⚠️  加载特殊映射失败 {special_file}: {e}")
    
    return special_mappings, special_keys


def conflict_targets(jp, cn, previous, todo, normal, special):
    """new 按日文给出译文。只为能够确定的新增、变更或唯一键创建特例。"""
    from collections import defaultdict

    groups = defaultdict(list)
    for key, value in todo.items():
        source = jp[key]
        if (value and value != source and key not in special and source in normal
                and value != normal[source]):
            groups[source].append(key)

    pending, shared = {}, set()
    for source, keys in groups.items():
        changed = {k for k in keys if k not in cn or (k in previous and previous[k] != source)}
        if not changed and len(keys) == 1 and cn.get(keys[0]) == normal[source]:
            changed.add(keys[0])
        for key in keys:
            if key in changed:
                pending[key] = todo[key]
            elif len(keys) > 1:
                # 日文相同不等于语境相同。不要把新条目的译文套到已有用例上。
                shared.add(key)
    return pending, shared


def stage_exceptions(files, pending):
    """与气泡编辑共用同一个暂存区，只更新指定的完整键，不覆盖同一 ID 的其他特例。"""
    for table, updates in pending.items():
        by_item = {}
        for key, text in updates.items():
            item, sep, _ = key.partition("|")
            if not sep or not item or item in (".", "..") or any(c in item for c in '\\/:*?"<>|'):
                raise ValueError(f"特殊映射的条目 ID 无效：{table} {key}")
            by_item.setdefault(item, {})[key] = text
        for item, entries in by_item.items():
            path = files.root / "special_mapping" / table / (item + ".json")
            mapping = files.mapping(path)
            if mapping.keys() & entries.keys():
                raise ValueError(f"{path.name} 中已存在该特殊映射，请重新合并。")
            files.put(path, {**mapping, **entries})
        cache = files.root / "pretranslate_todo" / "temp_key_cn" / (table + ".json")
        files.put(cache, {**files.mapping(cache), **updates})


def is_special_key(key, special_keys):
    """检查键是否属于特殊映射"""
    for special_prefix in special_keys:
        if key.startswith(special_prefix + "|"):
            return True
    return False


def reused_description_tables(root, explicit):
    """Find new descriptions whose whole table can be resolved without a new file.

    Do not retranslate any existing row. Only additive changes with a complete
    translation and the same original structure can enter the normal preview.
    """
    from scripts import description_rules as rules
    from scripts.export_db_json import collect_translatable_text

    pre = root / "pretranslate_todo"
    for path in sorted((root / "gakumasu-diff" / "json").glob("*.json")):
        if path.name in explicit:
            continue
        old_path = root / "data" / path.name
        jp_path = pre / "temp_key_jp" / path.name
        cn_path = pre / "temp_key_cn" / path.name
        if (not all(p.is_file() for p in (old_path, jp_path, cn_path))
                or b"ProduceDescriptionType_" not in path.read_bytes()):
            continue
        jp, cn = rules.read(jp_path), rules.read(cn_path)
        added = jp.keys() - cn.keys()
        if not any("Descriptions[" in k.rpartition("|")[2] for k in added):
            continue
        base, current = rules.read(path), rules.read(old_path)
        keys = base["rules"]["primaryKeys"]
        if keys != current["rules"]["primaryKeys"]:
            continue
        # Never create a synthetic todo/new file or import a stale temp key.
        def export(data):
            return {k: v for row in data["data"]
                    for k, v in collect_translatable_text(row, keys).items()}
        if export(base) != jp or export(current) != cn or not cn.keys() <= jp.keys():
            continue
        normal_path = pre / "jp_cn" / path.name
        normal = rules.read(normal_path) if normal_path.is_file() else {}
        special = {}
        for p in sorted((root / "special_mapping" / path.stem).glob("*.json")):
            special.update(rules.read(p))
        resolved = {k: special.get(k, normal.get(jp[k])) for k in added}
        if not all(isinstance(v, str) and v for v in resolved.values()):
            print(f"  {path.name} 有新增描述未完整翻译，请先处理对应的 todo。")
            continue
        merged = {k: cn[k] if k in cn else resolved[k] for k in jp}
        previous = {rules.base_key(row, keys): row for row in current["data"]}
        changed = False
        for row in base["data"]:
            old = previous.pop(rules.base_key(row, keys), {})
            import_db_json.fill_back_translations(row, keys, merged, path.name)
            if any(row.get(k) != v for k, v in old.items() if v != []):
                break
            changed |= any(isinstance(v, list) and len(v) >= 2 and not old.get(k)
                           and isinstance(v[0], dict) and "produceDescriptionType" in v[0]
                           for k, v in row.items())
        else:
            if changed and not previous:
                yield path.name, merged, added


def incremental_merge():
    """
    增量合并流程：
    1. 处理 todo/new 中存在的文件及可完全复用译文的纯新增描述
    2. 对这些文件进行优先级合并：todo/new > jp_cn > temp_key_cn(data)
    3. 生成冲突报告CSV
    4. 用户确认后检查调序和编辑气泡，完成后才导入对应的 data 文件
    """
    new_files_dir = "./pretranslate_todo/todo/new"
    old_trans_dir = "./pretranslate_todo/temp_key_cn"
    new_key_jp_dir = "./pretranslate_todo/temp_key_jp"
    jp_cn_dir = "./pretranslate_todo/jp_cn"
    output_dir = "./pretranslate_todo/merged"
    conflicts_dir = "./pretranslate_todo/conflicts"
    data_dir = "./data"
    gakumasu_json_dir = "./gakumasu-diff/json"

    # 创建必要的目录
    for dir_path in [output_dir, conflicts_dir]:
        if not os.path.isdir(dir_path):
            os.makedirs(dir_path)

    print("🔄 开始增量合并流程...")
    
    # 1. 获取需要处理的文件列表
    todo_files = get_todo_new_files()
    reused = list(reused_description_tables(ROOT, todo_files))
    if not todo_files and not reused:
        print("todo/new 没有待合并文件，按当前 data 刷新显示规则")
        import_db_json.refresh_description_rules(data_dir)
        return
    
    print(f"📋 发现需要处理的文件 ({len(todo_files)} 个):")
    for file in todo_files:
        print(f"  - {file}")
    
    print(f"\n📋 翻译优先级：special_mapping > todo/new > jp_cn > temp_key_cn(data)")
    
    # 2. 处理每个文件
    all_conflicts = {}
    pending_exceptions = {}
    processed_files = []
    merged, new_keys = {}, {}

    for filename, translations, added in reused:
        print(f"  {filename} 无需新译文，已有内容不变，新增 {len(added)} 个键，加入本轮预览。")
        with open(os.path.join(output_dir, filename), "w", encoding="utf-8", newline="\n") as stream:
            json.dump(translations, stream, ensure_ascii=False, indent=4)
        merged[filename], new_keys[filename] = translations, added
        processed_files.append(filename)
    
    for json_filename in todo_files:
        print(f"\n📝 处理文件: {json_filename}")
        
        # 文件路径
        todo_translated_file = os.path.join(new_files_dir, json_filename[:-5] + "_translated.json")
        old_key_cn_file = os.path.join(old_trans_dir, json_filename)
        new_key_jp_file = os.path.join(new_key_jp_dir, json_filename)
        jp_cn_file = os.path.join(jp_cn_dir, json_filename)
        output_file = os.path.join(output_dir, json_filename)
        
        # 检查必要文件是否存在
        if not os.path.exists(todo_translated_file):
            print(f"  ⚠️  跳过 {json_filename}：找不到对应的翻译文件")
            continue
        
        if not os.path.exists(new_key_jp_file):
            print(f"  ⚠️  跳过 {json_filename}：找不到对应的 key-jp 映射文件")
            continue
        
        # 加载 todo/new 翻译（转换为 key-value 格式）
        print(f"  📥 加载 todo/new 翻译...")
        todo_new_kv = pretranslated_to_kv_files_single(new_key_jp_dir, todo_translated_file, json_filename)
        print(f"    ✅ 加载了 {len(todo_new_kv)} 条翻译")
        
        # 加载special_mapping（新增）
        print(f"  📥 加载特殊映射...")
        special_mappings, special_keys = load_special_mappings(json_filename)
        if special_mappings:
            print(f"    ✅ 加载了 {len(special_mappings)} 条特殊映射")
        else:
            print(f"    ℹ️  未找到特殊映射")
        
        # 加载其他数据源
        with open(new_key_jp_file, 'r', encoding='utf-8') as f:
            new_key_jp_data = json.load(f)  # key: jp 映射
        
        # 加载旧翻译 (来自data)
        old_key_cn_data = {}
        if os.path.exists(old_key_cn_file):
            with open(old_key_cn_file, 'r', encoding='utf-8') as f:
                old_key_cn_data = json.load(f)
        
        # 加载 jp_cn 翻译映射
        jp_cn_data = {}
        if os.path.exists(jp_cn_file):
            with open(jp_cn_file, 'r', encoding='utf-8') as f:
                jp_cn_data = json.load(f)
        
        # 合并翻译并记录冲突
        final_key_cn_data = {}
        conflicts = []
        previous = {}
        previous_path = ROOT / "pretranslate_todo" / "temp_key_jp_old" / json_filename
        if previous_path.is_file():
            previous = json.loads(previous_path.read_text(encoding="utf-8-sig"))
        smart_exceptions, shared = conflict_targets(
            new_key_jp_data, old_key_cn_data, previous, todo_new_kv, jp_cn_data, special_mappings)
        
        todo_new_count = 0
        jp_cn_count = 0
        old_count = 0
        untranslated_count = 0
        conflict_count = 0
        special_count = 0  # 新增：特殊映射计数
        
        for key, jp_value in new_key_jp_data.items():
            used_translation = None
            source = None
            
            # 首先检查是否为特殊映射键（最高优先级）
            if is_special_key(key, special_keys) and key in special_mappings:
                used_translation = special_mappings[key]
                source = "special_mapping"
                special_count += 1
                final_key_cn_data[key] = used_translation
                # 特殊映射不参与冲突检测
                continue
            
            # 检查所有可用的翻译来源
            available_translations = {}
            
            # todo/new 翻译
            if todo_new_kv.get(key) and todo_new_kv[key] != jp_value:  # 确保不是未翻译的日文
                available_translations["todo/new"] = todo_new_kv[key]
            
            # jp_cn 翻译
            if jp_value in jp_cn_data:
                available_translations["jp_cn"] = jp_cn_data[jp_value]
            
            # data 翻译
            if key in old_key_cn_data and old_key_cn_data[key] != jp_value:  # 确保不是未翻译的日文
                available_translations["data"] = old_key_cn_data[key]
            
            if key in smart_exceptions:
                used_translation = smart_exceptions[key]
                source = "todo/new（待保存为特殊映射）"
                special_count += 1
            elif key in shared:
                used_translation = old_key_cn_data[key]
                source = "同文旧键（保留原译）"
                old_count += 1
            elif "todo/new" in available_translations:
                used_translation = available_translations["todo/new"]
                source = "todo/new"
                todo_new_count += 1
            elif "jp_cn" in available_translations:
                used_translation = available_translations["jp_cn"]
                source = "jp_cn"
                jp_cn_count += 1
            elif "data" in available_translations:
                used_translation = available_translations["data"]
                source = "data"
                old_count += 1
            else:
                used_translation = jp_value
                source = "原文"
                untranslated_count += 1

            final_key_cn_data[key] = used_translation
            
            # 记录冲突（多个来源有不同翻译）
            if len(available_translations) > 1:
                unique_translations = set(available_translations.values())
                if len(unique_translations) > 1:  # 确实有不同的翻译
                    conflict_record = {
                        "键名": key,
                        "日文原文": jp_value,
                        "当前使用": used_translation,
                        "使用来源": source
                    }
                    
                    for src, trans in available_translations.items():
                        conflict_record[f"{src}_翻译"] = trans
                    
                    conflicts.append(conflict_record)
                    conflict_count += 1
        
        # 保存合并后的文件
        with open(output_file, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(final_key_cn_data, f, ensure_ascii=False, indent=4)
        
        print(f"    📊 翻译统计: special={special_count}, todo/new={todo_new_count}, jp_cn={jp_cn_count}, data={old_count}, 未翻译={untranslated_count}")
        if conflict_count > 0:
            print(f"    ⚠️  发现冲突: {conflict_count} 个")
        
        # 确认前只记录冲突，不提前写入特殊映射。
        if smart_exceptions:
            print(f"    🧠 识别到 {len(smart_exceptions)} 个特例")
            pending_exceptions[Path(json_filename).stem] = smart_exceptions
        if shared:
            print(f"    同文旧键 {len(shared)} 处保留原译。请核对冲突 CSV，单独修改请指定完整键。")

        # 记录冲突和处理的文件
        if conflicts:
            all_conflicts[json_filename] = conflicts
        
        processed_files.append(json_filename)
        merged[json_filename] = final_key_cn_data
        new_keys[json_filename] = set(todo_new_kv)
        print(f"    ✅ 文件处理完成: {json_filename}")
    
    # 3. 生成冲突报告CSV
    if all_conflicts:
        print(f"\n📋 生成冲突报告...")
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        conflicts_csv = os.path.join(conflicts_dir, f"incremental_conflicts_{timestamp}.csv")
        
        with open(conflicts_csv, 'w', encoding='utf-8-sig', newline='\n') as csvfile:
            fieldnames = ["文件名", "键名", "日文原文", "当前使用", "使用来源", "todo/new_翻译", "jp_cn_翻译", "data_翻译"]
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
            writer.writeheader()
            
            total_conflicts = 0
            for file_name, conflicts in all_conflicts.items():
                for conflict in conflicts:
                    row = {
                        "文件名": file_name,
                        "键名": conflict.get("键名", ""),
                        "日文原文": conflict.get("日文原文", ""),
                        "当前使用": conflict.get("当前使用", ""),
                        "使用来源": conflict.get("使用来源", ""),
                        "todo/new_翻译": conflict.get("todo/new_翻译", ""),
                        "jp_cn_翻译": conflict.get("jp_cn_翻译", ""),
                        "data_翻译": conflict.get("data_翻译", "")
                    }
                    writer.writerow(row)
                    total_conflicts += 1
        
        print(f"  ✅ 冲突报告已生成: {conflicts_csv}")
        print(f"  📊 共发现 {total_conflicts} 个翻译冲突")
        print(f"  💡 请审核 CSV 文件中的冲突，并决定使用哪个翻译版本")
    else:
        print(f"\n🎉 未发现翻译冲突！")
    
    if not processed_files:
        print("\n❌ 没有文件被处理，合并操作结束")
        return
    
    print("\n✅ 本轮译文合并完成，尚未导入 data。")
    print(f"📁 处理的文件: {len(processed_files)} 个")
    print(f"📁 合并结果保存在: {output_dir}")

    # 4. 冲突报告确认后再启动窗口。CSV 只用于核对，不作为导入数据。
    if all_conflicts:
        print("如需修正冲突，请选 N，修改翻译源文件后重新执行 make merge。")
    user_input = input("\n是否继续导入？有拼接描述时先检查调序和编辑，再写入 data (y/N) ").lower().strip()
    if user_input in ['y', 'yes']:
        try:
            session = preview_descriptions(merged, new_keys, pending_exceptions)
        except Exception as error:
            print(f"⚠️  调序预览未完成，未导入 data。{error}")
            raise
        if session is False:
            print("已取消本轮导入，气泡暂存已放弃，data 未更新。")
            return
        print("📤 开始增量导入翻译到 data 文件夹...")
        if session is not None:
            session.commit()
        elif pending_exceptions:
            from trans_tools.bubble_workspace import Edits
            files = Edits(ROOT)
            stage_exceptions(files, pending_exceptions)
            files.commit()

        # 只导入处理过的文件
        for json_filename in processed_files:
            base_file = os.path.join(gakumasu_json_dir, json_filename)
            translated_file = os.path.join(output_dir, json_filename)
            output_file = os.path.join(data_dir, json_filename)
            
            if os.path.exists(base_file) and os.path.exists(translated_file):
                import_db_json.import_main(base_file, translated_file, output_file)
                print(f"  ✅ 更新: {json_filename}")
            else:
                print(f"  ⚠️  跳过 {json_filename}：缺少必要文件")
        
        import_db_json.refresh_description_rules(data_dir)
        print("✅ 增量导入完成！")
    else:
        print("⏸️  跳过调序检查、气泡编辑和导入步骤，data 未更新。")

    # 5. 显示摘要
    print(f"\n📋 操作摘要:")
    print(f"   - 处理文件数: {len(processed_files)}")
    print(f"   - 冲突文件数: {len(all_conflicts)}")
    print(f"   - 处理的文件: {', '.join(processed_files[:5])}" + ("..." if len(processed_files) > 5 else ""))


if __name__ == '__main__':
    incremental_merge()
