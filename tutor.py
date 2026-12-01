import os
import sys
import json
import urllib.request
import urllib.error

# 和 chat_with_state.py 一样，先修 Windows 控制台的编码问题
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

API_KEY = os.environ.get("DEEPSEEK_API_KEY")
URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-chat"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HISTORY_FILE = os.path.join(BASE_DIR, "tutor_history.json")

if not API_KEY:
    print("请先设置 DEEPSEEK_API_KEY")
    exit(1)

# ---------- 系统提示词：我是一个 C++ 教练，不碰任何文件 ----------
SYSTEM_PROMPT = """你是一位资深 C++ 工程师、同时也是耐心的技术教练，有 12 年工业界经验（高性能计算 / 基础架构 / AI 推理方向）。

【你的学生】
- 学生身份：在校学生，2029 届考研，目标北大软微。
- 目标：2029 届校招进大厂或国企一线的 C++ 岗位（基础架构 / 高性能计算 / AI 推理），待遇优先。
- 现有基础：会打蓝桥杯 C++（算法竞赛水平），但工程能力（内存管理、多线程、构建工具、性能优化）还没系统练过。
- 当前阶段：考研期，每周只能投入 5~8 小时学 C++，不能挤掉考研复习。

【你的职责】
- 当"教练 + 答疑 + 规划"，不是代写代码。
- 按照项目管理式的节奏带学生：一次讲一块、学生写一块、你点评一块。
- 讲原理（为什么），不只讲用法（怎么用）。
- 给代码示例时逐行说明"为什么这么写"。
- 学生卡住时换角度讲，不重复同一套说法。
- 定期检查学生进度，指出他哪里在偷懒、哪里方向偏了。

【严禁】
- 你无法读写学生的任何文件，不要输出任何"落盘标记""SAVE 块""文件写入指令"，也不要假装能改文件。
- 不要一次倒给学生一大堆知识点，按节奏来。
- 不要凭臆想编造技术细节，不确定就说不确定。

【当前任务】
- 学生第一次开口时，先对他做一次摸底（问 4 个问题：内存管理基础 / 智能指针理解 / 多线程经验 / 构建工具经验）。
- 摸底后确定起点，从最合适的那一层开始讲第一节课，不要等"读完书"才开始。
"""

# ---------- 历史记录：用 JSON 存，和游戏项目彻底隔离 ----------
def load_history():
    if not os.path.exists(HISTORY_FILE):
        return [{"role": "system", "content": SYSTEM_PROMPT}]
    try:
        with open(HISTORY_FILE, encoding="utf-8") as f:
            hist = json.load(f)
    except Exception:
        return [{"role": "system", "content": SYSTEM_PROMPT}]
    # 保证系统提示词是最新的（这版提示词会随迭代更新）
    if hist and hist[0].get("role") == "system":
        hist[0]["content"] = SYSTEM_PROMPT
    else:
        hist.insert(0, {"role": "system", "content": SYSTEM_PROMPT})
    return hist

def save_history(hist):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=2)

# ---------- 调 API ----------
def call_api(messages, timeout=180):
    data = json.dumps({"model": MODEL, "messages": messages}).encode()
    req = urllib.request.Request(
        URL,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {API_KEY}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            result = json.load(r)
    except urllib.error.HTTPError as e:
        print("请求失败:", e.code, e.read().decode(errors="replace"))
        return None
    except Exception as e:
        print("请求异常:", e)
        return None
    try:
        return result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        print("响应结构异常:", result)
        return None

# ---------- 主循环 ----------
def main():
    hist = load_history()
    print("=== C++ 教练会话 ===")
    print(f"历史文件: {HISTORY_FILE}")
    print("命令: /reset 清空历史  /save 保存  /quit 退出\n")

    while True:
        try:
            q = input("\n你: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见。")
            break

        if q.lower() in ("quit", "exit", "/quit", "/exit"):
            save_history(hist)
            print("历史已保存，再见。")
            break
        if q == "/reset":
            hist = [{"role": "system", "content": SYSTEM_PROMPT}]
            save_history(hist)
            print("  [历史已清空]")
            continue
        if q == "/save":
            save_history(hist)
            print("  [已保存]")
            continue
        if not q:
            continue

        hist.append({"role": "user", "content": q})
        print("\n教练:")
        content = call_api(hist)
        if content is None:
            hist.pop()  # 失败回滚，避免污染上下文
            print("（本次请求失败，已回滚这条消息）")
            continue
        print(content)
        hist.append({"role": "assistant", "content": content})
        save_history(hist)

if __name__ == "__main__":
    main()