import json
import os
from pathlib import Path


def load_special_mappings(category_dir):
    mappings = {}
    for path in sorted(category_dir.glob('*.json')):
        with path.open(encoding='utf-8-sig') as file:
            mappings.update(json.load(file))
    return mappings


def build_mapping(jp_data, cn_data, special, previous, file_name):
    # 同一句日文可能对应多个特例。只排除完整键，不排除整条记录。
    special_values = {}
    for key, translation in special.items():
        if key in jp_data:
            special_values.setdefault(jp_data[key], set()).add(translation)

    result = {}
    for key, source in jp_data.items():
        if key in special:
            # 仅剩特例时沿用旧通用译文，避免把上次误收的特例继续传下去。
            old = previous.get(source)
            if old and old.strip() and old not in special_values[source]:
                result.setdefault(source, old)
        elif key in cn_data:
            result[source] = cn_data[key]
        else:
            print(f"警告：在 {file_name} 中未找到ID {key} 的中文翻译，跳过")
    return result


def convert_files():
    # 获取脚本所在目录的父目录（项目根目录）
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.dirname(script_dir)
    
    # 定义源文件夹和目标文件夹
    jp_folder = os.path.join(project_root, 'pretranslate_todo', 'temp_key_jp')
    cn_folder = os.path.join(project_root, 'pretranslate_todo', 'temp_key_cn')
    output_folder = os.path.join(project_root, 'pretranslate_todo', 'jp_cn')
    
    # 逐表读取旧词典再更新，未参与本次转换的文件保留原样。
    os.makedirs(output_folder, exist_ok=True)
    special_folder = Path(project_root) / 'special_mapping'
    
    # 获取日语文件夹中的所有JSON文件
    jp_files = [f for f in os.listdir(jp_folder) if f.endswith('.json')]
    
    # 处理每个文件
    for file_name in jp_files:
        # 检查中文文件夹中是否存在同名文件
        if not os.path.exists(os.path.join(cn_folder, file_name)):
            print(f"警告：未找到对应的中文文件 {file_name}，跳过")
            continue
        
        # 读取日语和中文文件
        with open(os.path.join(jp_folder, file_name), 'r', encoding='utf-8') as jp_file:
            jp_data = json.load(jp_file)
        
        with open(os.path.join(cn_folder, file_name), 'r', encoding='utf-8') as cn_file:
            cn_data = json.load(cn_file)
        
        special = load_special_mappings(special_folder / Path(file_name).stem)
        output_path = os.path.join(output_folder, file_name)
        previous = {}
        if special and os.path.isfile(output_path):
            with open(output_path, encoding='utf-8-sig') as old_file:
                previous = json.load(old_file)
        new_data = build_mapping(jp_data, cn_data, special, previous, file_name)
        
        # 保存新文件
        with open(output_path, 'w', encoding='utf-8', newline='\n') as output_file:
            json.dump(new_data, output_file, ensure_ascii=False, indent=4)
        
        print(f"已处理文件: {file_name}")
    
    print(f"\n转换完成! 结果保存在 {output_folder} 文件夹中")

if __name__ == "__main__":
    convert_files()
