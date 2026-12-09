"""跨轮"课"的状态管理。

生命周期：
  1. 开启：/lesson <topic>    → start_lesson()，stage=1，AI 定 totalRounds
  2. 推进：/next 或 学生说"继续"  → advance_lesson()
  3. 结束：/done              → end_lesson()
  4. 放弃：/cancel            → clear_lesson()

状态存在 tutor_lesson.json，退出 tutor 再打开可续。
"""

import os
import json
import re

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LESSON_FILE = os.path.join(BASE_DIR, "tutor_lesson.json")

MAX_ROUNDS = 5


def load_lesson():
    if not os.path.exists(LESSON_FILE):
        return None
    try:
        with open(LESSON_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    if not isinstance(data, dict) or not data.get("topic"):
        return None
    return data


def save_lesson(lesson):
    with open(LESSON_FILE, "w", encoding="utf-8") as f:
        json.dump(lesson, f, ensure_ascii=False, indent=2)


def start_lesson(topic, jd_ref=""):
    warning = ""
    old = load_lesson()
    if old:
        warning = f"（放弃未完成的课「{old['topic']}」，原 stage {old.get('stage', 1)}/{old.get('totalRounds', '?')}）"
    lesson = {
        "topic": topic.strip(),
        "jdRef": (jd_ref or "").strip(),
        "stage": 1,
        "totalRounds": 0,
        "plan": [],
        "notes": "",
    }
    save_lesson(lesson)
    return lesson, warning


def parse_lesson_plan(reply_text):
    """从 AI 回复里抽 [[LESSON_PLAN: {...}]] 回写。抽不到就原样返回。"""
    lesson = load_lesson()
    if not lesson:
        return lesson
    m = re.search(r"\[\[LESSON_PLAN:\s*(\{.*?\})\s*\]\]", reply_text, re.DOTALL)
    if not m:
        return lesson
    try:
        data = json.loads(m.group(1))
    except Exception:
        return lesson
    rounds = int(data.get("totalRounds", 0) or 0)
    plan = data.get("plan") or []
    if not isinstance(plan, list):
        plan = []
    plan = [str(x) for x in plan][:MAX_ROUNDS]
    if rounds <= 0:
        rounds = len(plan) if plan else 3
    rounds = min(max(rounds, 2), MAX_ROUNDS)
    lesson["totalRounds"] = rounds
    lesson["plan"] = plan[:rounds]
    save_lesson(lesson)
    return lesson


def advance_lesson(notes=""):
    lesson = load_lesson()
    if not lesson:
        return None, "none"
    lesson["stage"] = int(lesson.get("stage", 1)) + 1
    if notes:
        lesson["notes"] = notes.strip()[:2000]
    total = int(lesson.get("totalRounds", 0) or 0)
    if total > 0 and lesson["stage"] > total:
        finished_topic = lesson["topic"]
        try:
            os.remove(LESSON_FILE)
        except OSError:
            pass
        return {"topic": finished_topic, "finished": True}, "done"
    save_lesson(lesson)
    return lesson, "advanced"


def end_lesson(notes=""):
    lesson = load_lesson()
    if not lesson:
        return None
    topic = lesson["topic"]
    try:
        os.remove(LESSON_FILE)
    except OSError:
        pass
    return topic


def clear_lesson():
    if os.path.exists(LESSON_FILE):
        try:
            os.remove(LESSON_FILE)
        except OSError:
            pass


def render_lesson_summary(lesson):
    if not lesson:
        return "（当前没有正在进行的课）"
    topic = lesson.get("topic", "?")
    stage = lesson.get("stage", 1)
    total = int(lesson.get("totalRounds", 0) or 0)
    plan = lesson.get("plan", [])
    jd = lesson.get("jdRef", "")
    lines = [f"当前课：{topic}" + (f"（对应 JD：{jd}）" if jd else "")]
    if total > 0:
        lines.append(f"进度：第 {stage} / {total} 轮")
        for i, p in enumerate(plan, 1):
            mark = "◀ 当前" if i == stage else ("✓" if i < stage else "·")
            lines.append(f"  {mark} 第 {i} 轮：{p}")
    else:
        lines.append("进度：第 1 轮（AI 还没定总轮数，等它给出 [[LESSON_PLAN]]）")
    notes = lesson.get("notes", "")
    if notes:
        lines.append(f"备注：{notes}")
    return "\n".join(lines)


def lesson_prompt_block(lesson):
    if not lesson:
        return ""
    topic = lesson.get("topic", "?")
    stage = lesson.get("stage", 1)
    total = int(lesson.get("totalRounds", 0) or 0)
    plan = lesson.get("plan", [])
    jd = lesson.get("jdRef", "")
    head = f"【当前课】{topic}" + (f"（JD：{jd}）" if jd else "")
    if total > 0:
        lines = [head, f"你在第 {stage} / {total} 轮。"]
        if plan:
            cur = plan[stage - 1] if 0 < stage <= len(plan) else "（超出大纲，收尾）"
            lines.append(f"本轮该讲：{cur}")
            if stage < len(plan):
                lines.append(f"下一轮预告：{plan[stage]}")
        lines.append("按【跨轮教学】的规矩讲：不要一次讲完整节课，只讲本轮这块。")
    else:
        lines = [
            head,
            "这是第 1 轮，还没定轮数。",
            "本轮开头必须给出下面这行（独占一行），然后按 stage 1 的规矩讲：",
            '[[LESSON_PLAN: {"totalRounds": 3, "plan": ["概念与反例", "最小可跑代码", "练习与验收"]}]]',
            "（totalRounds 你自己定，2~5 之间；plan 每项对应一轮要讲什么）",
        ]
    notes = lesson.get("notes", "")
    if notes:
        lines.append(f"学生备注：{notes}")
    return "\n".join(lines)