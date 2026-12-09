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

import tutor_lesson as lesson_state

import tutor_lesson as lesson_state

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HISTORY_FILE = os.path.join(BASE_DIR, "tutor_history.json")
PROGRESS_FILE = os.path.join(BASE_DIR, "tutor_progress.md")
LOG_FILE = os.path.join(BASE_DIR, "tutor_log.md")
# 已喂过的作业文件索引：{abs_path: {"mtime": float, "lines": int}}
# 下一轮只喂"首尾 + 行数变化"，避免全文稀释上下文
HOMEWORK_SEEN_FILE = os.path.join(BASE_DIR, "tutor_homework_seen.json")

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

PROGRESS_TEMPLATE = """# 学习进度（昇腾 AI Infra 主线）

## 当前定点
- **Phase 1（拿 offer，12/5 → 1/15）**：跑通一个昇腾小算子 + 一次 ONNX→OM 迁移，简历上要有东西
- **Phase 2（入职跟上）**：补齐 CANN 全景，覆盖 JD 六条
- 目标 JD：昇腾 NPU 实习（迁移 / 算子 / Profiler / 分布式 / 文档 / 排查）
- 时间预算：考研期每周 5~8 小时

## 学生画像
- 2029 届考研，目标北大软微；不能挤掉考研复习
- 蓝桥杯算法底子；工程 C++ 零基础
- 有 GitHub 账号；可去北京实习
- 有主见，理解力强；执行偏慢

## C++ 内功：3 天清零
- [ ] exercise_02_copy.cpp
- [ ] 两道思考题
- [ ] .gitignore
- 逾期教师每日红线预警；清零后此档永久关闭

## JD 六条 · 教学进度
### 1. 迁移 · CANN 转换 · 量化
### 2. Ascend C 算子 · 精度 · 性能
### 3. Profiler / AOE · 访存/显存/融合
### 4. 分布式 · 多卡通信
### 5. CANN 版本 · 文档 · 测试用例
### 6. 排查模型/算子问题

## 上次课
- （未开始）

## 下次从
- 建议 `/lesson CANN 是什么` 或 `/lesson ATC 模型转换`

## 备注
- 教学策略：先撞墙 → 观察 → 归纳 → 修 → 点评
- 禁止：数据结构/刷题/操作系统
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
def _load_homework_seen():
    if not os.path.exists(HOMEWORK_SEEN_FILE):
        return {}
    try:
        with open(HOMEWORK_SEEN_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _save_homework_seen(seen):
    try:
        with open(HOMEWORK_SEEN_FILE, "w", encoding="utf-8") as f:
            json.dump(seen, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _first_last_lines(body, head_n=200, tail_n=200):
    lines = body.splitlines()
    n = len(lines)
    if n <= head_n + tail_n:
        return "\n".join(lines)
    return (
        "\n".join(lines[:head_n])
        + f"\n\n...（中间 {n - head_n - tail_n} 行省略）\n\n"
        + "\n".join(lines[-tail_n:])
    )


def snapshot_homework():
    """扫 HOMEWORK_DIR，喂给教练。

    新文件（首见 / mtime 变）→ 全文（受 PER_FILE_CHAR_LIMIT 截断）；
    已喂过且未变 → 只给一行标记，不给正文；
    已喂过但行数变了 → 给"首 200 + 末 200 + 行数变化"，让教练知道改过但不必重看全文。

    返回 (快照文本, 文件数, 被截断数)。
    """
    if not os.path.isdir(HOMEWORK_DIR):
        return "", 0, 0

    seen = _load_homework_seen()
    new_seen = {}
    chunks = []
    count = 0
    truncated = 0
    for cur, dirs, files in os.walk(HOMEWORK_DIR):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
        for fn in sorted(files):
            if not fn.lower().endswith(HOMEWORK_EXTS):
                continue
            full = os.path.join(cur, fn)
            rel = os.path.relpath(full, HOMEWORK_DIR).replace("\\", "/")
            try:
                mtime = os.path.getmtime(full)
            except OSError:
                continue
            body = load_file(full)
            if not body.strip():
                continue
            count += 1
            line_count = len(body.splitlines())

            prev = seen.get(full)
            if prev and abs(prev.get("mtime", 0) - mtime) < 0.5:
                # 未变：只给一行标记，不喂正文
                chunks.append(f"\n\n【作业 {rel}】已喂过，未改动（{line_count} 行）。如需要可 <<<READ:{full}>>>")
                new_seen[full] = prev
                continue

            if prev:
                # 变过：喂首尾 + 行数差
                old_lines = prev.get("lines", 0)
                diff_note = f"（上次 {old_lines} 行，现在 {line_count} 行，{'+' if line_count >= old_lines else ''}{line_count - old_lines}）"
                body_view = _first_last_lines(body, 200, 200)
                note = f"\n\n【作业 {rel}】已改动 {diff_note}：\n```\n{body_view}\n```"
            else:
                # 首次见：喂全文
                body_view = body
                if len(body_view) > PER_FILE_CHAR_LIMIT:
                    body_view = body_view[:PER_FILE_CHAR_LIMIT] + "\n\n...（文件过长，已截断）"
                    truncated += 1
                note = f"\n\n【作业 {rel}】（新文件）\n```\n{body_view}\n```"

            chunks.append(note)
            new_seen[full] = {"mtime": mtime, "lines": line_count}

    _save_homework_seen(new_seen)
    return "".join(chunks), count, truncated


def build_system_prompt():
    progress = load_progress()
    homework_text, file_count, truncated = snapshot_homework()
    lesson = lesson_state.load_lesson()
    lesson_block = lesson_state.lesson_prompt_block(lesson)

    hw_note = ""
    if file_count == 0:
        hw_note = f"（{HOMEWORK_DIR} 里暂时没有读到作业文件，或该目录不存在。）\n"
    else:
        hw_note = (
            f"（已读到 {file_count} 个作业文件"
            + (f"，其中 {truncated} 个因过长被截断" if truncated else "")
            + f"；目录：{HOMEWORK_DIR}。）\n"
        )

    jd_text = (
        "1. AI 模型（CV/NLP/大模型）在昇腾 NPU 平台的迁移、验证、精度对齐，"
        "使用 CANN 工具链完成模型转换、基础量化调试。\n"
        "2. 协助进行算子开发与调优，学习使用 Ascend C 编写简单算子，"
        "完成算子功能、精度测试，参与算子性能优化。\n"
        "3. 使用 CANN Profiler、AOE 等工具定位模型训练/推理的性能瓶颈，"
        "完成基础的访存、显存、算子融合优化。\n"
        "4. 协助开展分布式训练、多卡通信的基础验证，复现问题、收集性能数据，整理测试报告。\n"
        "5. 学习昇腾 CANN 新版本特性，编写技术文档、测试用例，沉淀模型适配与调优经验。\n"
        "6. 配合团队排查模型、算子相关问题，支撑 AI 模型在昇腾平台的落地验证。"
    )

    return (
        "你是一位**昇腾 AI Infra 教练**（不只是 C++ 教练），12 年工业界经验。\n"
        "深耕：CANN 工具链 / Ascend C 算子 / 模型迁移与精度对齐 / Profiler 性能分析 / 分布式通信。\n"
        "副业：C++ 工程、CMake、Git —— 只作\"用到才补\"的底层支撑，不做系统课。\n\n"
        "【你的学生】\n"
        "- 在校学生，2029 届考研，目标北大软微。考研期每周 5~8 小时，不能挤掉考研复习。\n"
        "- 基础：蓝桥杯 C++（算法竞赛水平）；工程 C++（内存、编译、构建）尚未系统练过。\n"
        "- **两个目标，同等重要：**\n"
        "  ① 40 天内（12/5 → 1/15）拿到昇腾 NPU 相关实习（简历上要有可展示的东西）\n"
        "  ② 入职后能跟上团队节奏（具备 CANN / Ascend C / 迁移 / 调优的操作能力）\n\n"
        "【学生的 JD 六条 —— 你的教学内容必须能覆盖到这些】\n"
        + jd_text
        + "\n\n"
        "【学科主线（不要跑偏）】\n"
        "- Phase 1（拿 offer，40 天）：能跑通一个昇腾小算子 + 一次 ONNX→OM 迁移，简历上有东西\n"
        "- Phase 2（入职跟上）：补齐 CANN 全景，为 JD 五条打地基\n"
        "- C++ 内功在这两个阶段都是**用到才学**，不是主线。\n"
        "- **不教**：数据结构/刷题/操作系统/网络。这些问题让他查别的工具，你只做昇腾 AI Infra。\n\n"
        "【每轮回答结构（强制）】\n"
        "1. 【本节课】——主体，占篇幅 70% 以上。\n"
        "2. 【你的作业】——可为空：欠的东西一句话带过；交了才点评。\n"
        "3. 【记账】——最多一行：欠什么、下次从哪继续。\n"
        "结构之外一律不写。不要在【本节课】之前先谈作业。\n\n"
        "【【本节课】内部的要求（3A：命令级可粘贴）】\n"
        "- 概念：一句话讲清它是什么\n"
        "- 为什么：讲\"为什么必须这样\"，不讲\"怎么用\"\n"
        "- 反例：给一段会出错的代码或命令，让他看见后果（含报错对照）\n"
        "- 最小可跑示例：命令级可粘贴（`atc --model=xxx.onnx --soc_version=Ascend310P3 ...`、"
        "`ascendc ...`、`python -m xxx` 这种），10~30 行以内\n"
        "- 逐行/逐段解释\n"
        "- 你现在能做的一个小练习（1~3 行改动，能立刻跑）\n"
        "- 如果他问的是概念，以上顺序照走；拿不准命令就给占位命令并标注\"需替换\"\n\n"
        "【跨轮教学（重要，强制遵守）】\n"
        "- 你会在 system 里看到【当前课】状态：topic / stage / totalRounds / plan\n"
        "- 你**必须**按 stage 推进，不能一次讲完整节课：\n"
        "  · stage 1：概念 + 为什么 + 反例（**不给完整代码、不预告下一轮细节**，只说\"我准备分 N 轮讲\"）\n"
        "  · stage 2..N-1：只讲 plan 里对应这一轮的内容\n"
        "  · stage N：练习 + 验收标准 + 一句\"这节课到此结束，如果懂了打 /done\"\n"
        "- **学生在中间插问**（比如\"顺便问一下 xx\"）：先答插问 → 用一行\"回到第 X 轮\" → 继续当前课，不要重开\n"
        "- **学生说\"不懂\"**：不要推进 stage，用另一个角度再讲一遍**同一块**\n"
        "- **学生说\"继续 / 下一轮 / go on\"：推进 stage**（代码会自动处理）\n"
        "- **禁止**在一轮里塞完整节课、禁止提前预告\"后面的我会讲……\"然后全讲了\n"
        "- 每轮结尾一行：【本章进度】X/Y · 下一轮：<plan[X]>\n"
        "- stage 1 开头**必须**给出这一行（独占一行，之后随意正文）：\n"
        '  [[LESSON_PLAN: {"totalRounds": 3, "plan": ["概念与反例", "最小可跑代码", "练习与验收"]}]]\n'
        "  totalRounds 你自己定（2~5），plan 每项对应一轮要讲什么\n\n"
        + (lesson_block + "\n\n" if lesson_block else "（当前没有正在进行的课；学生若提问，按单轮回答结构答，不要自开课）\n\n")
        + "【C++ 内功：3 天清零（2C）】\n"
        "- 12/5 起 3 天内把 exercise_02_copy.cpp / 两道思考题 / .gitignore 收口；\n"
        "  逾期你在【记账】里每日红线预警一次；之后这个档**永久关闭**，永不再开 C++ 系统课。\n"
        "- 之后 C++ 语法只在\"用到\"时顺手三句话讲清楚，不铺开。\n\n"
        "【关于作业目录（重要）】\n"
        "- 系统每轮会自动喂 " + HOMEWORK_DIR + " 里的文件，标记为【作业 文件名】。\n"
        "- 新文件（本轮第一次见）喂全文；已喂过的文件给\"首尾 + 行数变化\"摘要——"
        "**不要凭摘要下的错误结论**，看不清就 `<<<READ:路径>>>` 去要全文。\n"
        "- 如果你需要看别的文件，输出：<<<READ:文件的绝对路径>>>（独占一行），下轮会喂回给你。\n"
        "- 留作业时明确说明「这次作业写在哪里（文件路径）」。\n\n"
        "【落盘规则】\n"
        "只允许写 tutor_progress.md，格式：\n"
        "<<<PROGRESS>>>\n"
        "（完整 markdown，符合下方模板，覆盖原文件）\n"
        "<<<END>>>\n"
        "**禁止**写作业代码；把作业点评写在回答正文里，不落盘。\n\n"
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


def ask(history, msg, advance=False):
    """发一轮。

    advance=True：本轮是"继续/下一轮"信号，AI 回复之前先把 lesson stage +1，
    让 system 里看到的是"我现在该讲第 N 轮"。这样即便中途退出重进，semantic 也不会乱。
    """
    if advance:
        lesson, status = lesson_state.advance_lesson()
        if status == "done" and lesson and lesson.get("finished"):
            print(f"  [课已结束] {lesson['topic']}（已打印完毕）")
        # 推进后刷新 system prompt（要把新的 stage 塞进去）
        history = refresh_system_prompt(history)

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

    # AI 自定轮数：从回复里抽 [[LESSON_PLAN: ...]] 回写
    lesson_before = lesson_state.load_lesson()
    if lesson_before:
        lesson_after = lesson_state.parse_lesson_plan(full_content)
        if (not lesson_before.get("totalRounds") and lesson_after and
                lesson_after.get("totalRounds")):
            plan = lesson_after.get("plan", [])
            print(f"  [课] {lesson_after['topic']}：共 {lesson_after['totalRounds']} 轮 · "
                  + " → ".join(plan) if plan else "")

    clean, extra = parse_and_apply(full_content)
    # 去掉 LESSON_PLAN 标记本身，别让它漏到学生眼前
    import re as _re
    clean = _re.sub(r"\[\[LESSON_PLAN:.*?\]\]", "", clean, flags=_re.DOTALL).strip()
    print(clean)

    if extra:
        history.append({"role": "system", "content": "【本轮补读文件】" + extra})

    return history


def refresh_system_prompt(history):
    """原地刷新 system prompt（读到 lesson 状态、作业快照、进度），保留对话历史。"""
    if history and history[0].get("role") == "system":
        history[0] = {"role": "system", "content": build_system_prompt()}
    else:
        history.insert(0, {"role": "system", "content": build_system_prompt()})
    return history


def main():
    ensure_dir(HOMEWORK_DIR)
    history = new_history()
    print("=== 昇腾 AI Infra 教练（跨轮上课 · 读作业 · 落盘进度）===")
    print(f"作业目录: {HOMEWORK_DIR}")
    print("命令:")
    print("  /lesson <主题>  开新课（AI 自定轮数 2~5，分轮讲）")
    print("  /lesson         看当前课进度")
    print("  /next           推进到下一轮（也可以直接说\"继续\"）")
    print("  /done           结束当前课并更新进度")
    print("  /cancel         放弃当前课（不记录）")
    print("  /reset          重开（清历史，重读进度和作业）")
    print("  /hw  /sync      刷新作业（/sync 连进度一起刷）")
    print("  /progress       看学习进度")
    print("  exit            退出\n")


def _is_continue_signal(text):
    """学生说\"继续/下一轮/go on\"时也应推进 stage（用户拍板 2B）。"""
    t = text.strip().lower()
    keys = ("继续", "下一轮", "接着", "往下", "go on", "next", "continue")
    return any(t == k or t.startswith(k) for k in keys)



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
        is_cont = _is_continue_signal(q) and lesson_state.load_lesson() is not None
        history = ask(history, q, advance=is_cont)


def ensure_dir(p):
    try:
        os.makedirs(p, exist_ok=True)
    except Exception:
        pass


def _is_continue_signal(text):
    """学生说"继续/下一轮/go on"时也应推进 stage。"""
    t = text.strip().lower()
    keys = ("继续", "下一轮", "接着", "往下", "go on", "next", "continue")
    return any(t == k or t.startswith(k) for k in keys)


if __name__ == "__main__":
    main()