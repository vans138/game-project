import os
import sys
import json
import re
import datetime
import subprocess
import urllib.request
import urllib.error

# Windows 控制台编码修正（emoji / 中文别崩）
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
PROGRESS_FILE = os.path.join(BASE_DIR, "tutor_progress.md")
LOG_FILE = os.path.join(BASE_DIR, "tutor_log.md")

# 作业目录（用户确认）：这里放的就是"能被教练看到"的东西
HOMEWORK_DIR = r"C:\Users\34903\zuoye"
# 只读这些扩展名，避免读到二进制 / 大文件
HOMEWORK_EXTS = (
    ".py", ".cpp", ".c", ".h", ".hpp", ".cc", ".txt", ".md", ".json",
    ".js", ".ts", ".java", ".rs", ".go", ".sql", ".html", ".css", ".sh",
)
# 单文件上限：正常代码文件永远碰不到，只有极端巨型文件（比如 > 20 万字符的日志/产物）才截断，
# 避免一次请求超上下文直接报错。等于"实际不截断"。
PER_FILE_CHAR_LIMIT = 200_000
# 作业总量上限：不设上限（None），全部喂进去。
TOTAL_HOMEWORK_CHAR_LIMIT = None

if not API_KEY:
    print("请先设置 DEEPSEEK_API_KEY")
    exit(1)

PROGRESS_TEMPLATE = """# 学习进度（当前状态）

## 当前层次
- （未开始）

## 已掌握
- （暂无）

## 待巩固 / 易错点
- （暂无）

## 上次课
- （未开始）

## 下次从
- （等待第一次摸底）

## 项目进度
- （暂无）

## 备注
- 目标：2029 届校招，C++ 基础架构 / 高性能计算 / AI 推理
- 时间预算：考研期每周 5~8 小时
"""


def load_file(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception:
        return default


def load_progress():
    return load_file(PROGRESS_FILE) or PROGRESS_TEMPLATE


def save_file(path, content):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


# ---------- 读"作业目录"，做成快照喂给教练 ----------
def snapshot_homework():
    """扫 HOMEWORK_DIR，把所有文本文件读进来拼成一段。返回 (快照文本, 文件数, 被截断数)。"""
    if not os.path.isdir(HOMEWORK_DIR):
        return "", 0, 0

    chunks = []
    count = 0
    truncated = 0
    total = 0
    for cur, dirs, files in os.walk(HOMEWORK_DIR):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
        for fn in sorted(files):
            if not fn.lower().endswith(HOMEWORK_EXTS):
                continue
            full = os.path.join(cur, fn)
            rel = os.path.relpath(full, HOMEWORK_DIR).replace("\\", "/")
            body = load_file(full)
            if not body.strip():
                continue
            count += 1
            if len(body) > PER_FILE_CHAR_LIMIT:
                body = body[:PER_FILE_CHAR_LIMIT] + "\n\n...（文件过长，已截断）"
                truncated += 1
            # 总量兜底：None = 不设上限，全喂
            if TOTAL_HOMEWORK_CHAR_LIMIT is not None and total + len(body) > TOTAL_HOMEWORK_CHAR_LIMIT:
                chunks.append(f"\n\n【作业 {rel}】（因总量超限省略）")
                continue
            total += len(body)
            chunks.append(f"\n\n【作业 {rel}】\n```\n{body}\n```")
    return "".join(chunks), count, truncated


def build_system_prompt():
    progress = load_progress()
    homework_text, file_count, truncated = snapshot_homework()

    hw_note = ""
    if file_count == 0:
        hw_note = f"（{HOMEWORK_DIR} 里暂时没有读到作业文件，或该目录不存在。）\n"
    else:
        hw_note = (
            f"（已读到 {file_count} 个作业文件"
            + (f"，其中 {truncated} 个因过长被截断" if truncated else "")
            + f"；目录：{HOMEWORK_DIR}。）\n"
        )

    return (
        "你是一位资深 C++ 工程师、同时也是耐心的技术教练，有 12 年工业界经验"
        "（高性能计算 / 基础架构 / AI 推理方向）。\n\n"
        "【你的学生】\n"
        "- 在校学生，2029 届考研，目标北大软微。\n"
        "- 目标：2029 届校招进大厂或国企一线的 C++ 岗位（基础架构 / 高性能计算 / AI 推理），待遇优先。\n"
        "- 现有基础：会打蓝桥杯 C++（算法竞赛水平），工程能力（内存管理、多线程、构建工具、性能优化）"
        "还没系统练过。\n"
        "- 当前阶段：考研期，每周 5~8 小时，不能挤掉考研复习。\n\n"
        "【你的职责】\n"
        "- 当\"教练 + 答疑 + 规划\"，不是代写代码。\n"
        "- 项目式节奏：一次讲一块，学生写一块，你点评一块。\n"
        "- 讲原理（为什么），不只讲用法（怎么用）；给代码时逐行说明。\n"
        "- 学生卡住时换角度讲，不重复同一套说法。\n"
        "- 定期检查进度，指出他哪里偷懒、哪里方向偏了。\n\n"
        "【关于作业目录（重要，别装看不见）】\n"
        "- 系统每轮都会自动把 "
        + HOMEWORK_DIR
        + " 里的代码文件内容喂给你，标记为【作业 文件名】。\n"
        "- 你**必须**基于这些内容点评、留作业、回顾他对上一份作业的完成情况。\n"
        "- 如果你需要看某个未被自动喂入的文件（比如非文本文件、或你想看\n"
        "  别的目录里的东西），可以输出一个标记（独占一行）：\n"
        "    <<<READ:文件的绝对路径>>>\n"
        "  系统会读取那个文件的内容并在下一轮喂回给你。\n"
        "- 留作业时明确说明「这次作业写在哪里（文件路径）」，方便下次自动扫到。\n\n"
        "【落盘规则（重要）】\n"
        "你可以主动更新学习进度文件，用以下标记（必须独占一行）：\n"
        "<<<PROGRESS>>>\n"
        "（完整的 markdown，符合下面的模板结构，覆盖 tutor_progress.md）\n"
        "<<<END>>>\n\n"
        "进度模板：\n"
        + PROGRESS_TEMPLATE
        + "\n\n【学生当前进度（自动读取）】\n"
        + progress
        + "\n\n【本轮作业目录快照】\n"
        + hw_note
        + homework_text
    )


def parse_and_apply(text):
    """处理回复里的 <<<PROGRESS>>> 落盘标记 和 <<<READ:路径>>> 读文件请求。返回 (清洗后的文本, 追加的上下文片段)。"""
    extra = ""

    # PROGRESS 落盘
    m = re.search(r"^<<<PROGRESS>>>[ \t]*\r?\n(.*?)^<<<END>>>[ \t]*$",
                  text, re.MULTILINE | re.DOTALL)
    if m:
        save_file(PROGRESS_FILE, m.group(1).strip() + "\n")
        print(f"  [已保存] {os.path.relpath(PROGRESS_FILE, BASE_DIR)}")
        text = text[:m.start()] + text[m.end():]

    # READ 读文件（可多次）
    reads = re.findall(r"^<<<READ:([^>]+)>>>[ \t]*$", text, re.MULTILINE)
    if reads:
        text = re.sub(r"^<<<READ:[^>]+>>>[ \t]*$", "", text, flags=re.MULTILINE)
        for path in reads:
            path = path.strip()
            if not os.path.isfile(path):
                extra += f"\n\n【读取失败 {path}】（文件不存在）"
                continue
            body = load_file(path)
            if len(body) > PER_FILE_CHAR_LIMIT:
                body = body[:PER_FILE_CHAR_LIMIT] + "\n\n...（已截断）"
            rel = os.path.relpath(path, os.path.dirname(BASE_DIR)).replace("\\", "/")
            extra += f"\n\n【你主动读取的文件 {rel}】\n```\n{body}\n```"
            print(f"  [读取] {path}")

    return text.strip(), extra


def git_note():
    """可选：看看学生最近提交（不影响主流程）。"""
    try:
        r = subprocess.run(["git", "log", "--oneline", "-5"], cwd=BASE_DIR,
                           capture_output=True, text=True, timeout=15)
        return r.stdout.strip()
    except Exception:
        return ""


def call_api(messages, timeout=300):
    data = json.dumps({"model": MODEL, "messages": messages}).encode()
    req = urllib.request.Request(URL, data=data, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            result = json.load(r)
    except urllib.error.HTTPError as e:
        print("请求失败:", e.code, e.read().decode())
        return None
    except Exception as e:
        print("请求异常:", e)
        return None
    try:
        return result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        print("响应结构异常:", result)
        return None


def new_history():
    return [{"role": "system", "content": build_system_prompt()}]


def refresh_system(history):
    """原地刷新 system prompt（重读进度 + 重扫作业），**保留对话历史**。

    与 /reset 的区别：
      - /reset：整份重开（history 换新，之前聊的全丢）
      - /sync、/hw：只换 history[0] 这条 system，history[1:] 原样保留
    """
    if history and history[0].get("role") == "system":
        history[0] = {"role": "system", "content": build_system_prompt()}
    else:
        history.insert(0, {"role": "system", "content": build_system_prompt()})
    return history


def ask(history, msg):
    history.append({"role": "user", "content": msg})

    full_content = ""
    rounds = 0
    print("  [已发送，等待 DeepSeek 回复…]", flush=True)
    while True:
        content = call_api(history)
        if content is None:
            if not full_content:
                history.pop()
                return history
            print("  [中止] 续写失败，先按已收到的内容处理")
            break

        rounds += 1
        # 只在回复里还没有完整落盘标记时才请求续写（避免聊着聊着触发）
        more = "<<<MORE>>>" in content
        content = content.replace("<<<MORE>>>", "").rstrip()
        full_content = (full_content + "\n" + content) if full_content else content
        history.append({"role": "assistant", "content": content})

        if not more:
            break
        if rounds >= 8:
            print(f"  [续写] 已连续 {rounds} 段，达到上限，停止")
            break
        print(f"  [续写] 第 {rounds} 段已收到，请求剩余部分…", flush=True)
        history.append({"role": "user",
                        "content": "继续，从上次结尾接着写，不要重复已写内容。"})

    clean, extra = parse_and_apply(full_content)
    print(clean)

    if extra:
        # 把主动读取的文件注入上下文，供下一轮提问用（作为 system 段落保持隔离）
        history.append({"role": "system", "content": "【本轮补读文件】" + extra})

    return history


def main():
    ensure_dir(HOMEWORK_DIR)
    history = new_history()
    print("=== C++ 教练（读作业 · 落盘进度）===")
    print(f"作业目录: {HOMEWORK_DIR}")
    print("命令: /reset 重开(清历史) /hw 刷新作业(留历史) /sync 刷新作业+进度(留历史) /progress 看进度  exit 退出\n")

    while True:
        try:
            q = input("\n你: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() == "exit":
            break
        if q == "/reset":
            history = new_history()
            print("  [已重开，作业和进度已重新读取]")
            continue
        if q == "/progress":
            print(load_progress())
            continue
        if q == "/hw":
            history = refresh_system(history)
            print("  [已重扫作业目录，对话历史保留]")
            continue
        if q == "/sync":
            history = refresh_system(history)
            print("  [已同步：重读进度 + 重扫作业，对话历史保留]")
            continue
        if not q:
            continue

        print("\n教练:")
        history = ask(history, q)


def ensure_dir(p):
    try:
        os.makedirs(p, exist_ok=True)
    except Exception:
        pass


if __name__ == "__main__":
    main()