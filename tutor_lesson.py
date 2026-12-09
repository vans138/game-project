"""跨轮"课"的状态管理。

一节课的生命周期：
  1. 开启：/lesson <topic>    → start_lesson()，stage=1，AI 自定 totalRounds
  2. 推进：/next 或 学生说"继续"  → advance_lesson()
  3. 结束：学生 /done 或 AI 讲到 stage==totalRounds 并给出练习 → end_lesson()
  4. 放弃：/cancel            → clear_lesson()

状态存在 tutor_lesson.json，退出 tutor 再打开可续。
"""

import os
import json

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LESSON_FILE = os.path.join(BASE_DIR, "tutor_lesson.json")

# AI 自定轮数上限（用户定：上限 5，防止无限拖）
MAX_ROUNDS = 5


def load_lesson():
    """读当前课；不存在/损坏 → None。"""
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
    """开一节新课。返回 (lesson, warning)。

    AI 自己定轮数 —— 这条只是"占位"，真正轮数和 plan 在 AI 第一轮回答里给出，
    由 parse_lesson_plan() 回写。这里先给 totalRounds=0（表示"还没定"）。
    """
    warning = ""
    old = load_lesson()
    if old:
        warning = f"（放弃未完成的课「{old['topic']}」，原 stage {old.get('stage', 1)}/{old.get('totalRounds', '?')}）"
    lesson = {
        "topic": topic.strip(),
        "jdRef": (jd_ref or "").strip(),
        "stage": 1,
        "totalRounds": 0,       # 0 = AI 还没定
        "plan": [],
        "notes": "",
    }
    save_lesson(lesson)
    return lesson, warning


def parse_lesson_plan(reply_text):
    """从 AI 回复里抽取轮数与大纲，回写当前课。

    AI 被要求在 stage 1 开头写这么一行（独占一行的 JSON 注释）：
        [[LESSON_PLAN: {"totalRounds": 3, "plan": ["概念与反例", "最小可跑代码", "练习与验收"]}]]
    抽不到就保持现状（totalRounds=0），下一轮 prompt 会提醒 AI 补上。
    """
    import re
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
    # 记录一下本轮 AI 说的话，供下轮参考（截断，别把 json 撑爆）
    save_lesson(lesson)
    return lesson


def advance_lesson(notes=""):
    """推进 stage +1。超过 totalRounds → 自动结束并返回 (None, 'done')。"""
    lesson = load_lesson()
    if not lesson:
        return None, "none"
    lesson["stage"] = int(lesson.get("stage", 1)) + 1
    if notes:
        lesson["notes"] = notes.strip()[:2000]
    total = int(lesson.get("totalRounds", 0) or 0)
    if total > 0 and lesson["stage"] > total:
        # 讲完最后一轮，清掉状态（但把内容写回 progress 由调用方决定）
        finished_topic = lesson["topic"]
        os.remove(LESSON_FILE) if os.path.exists(LESSON_FILE) else None
        return {"topic": finished_topic, "finished": True}, "done"
    save_lesson(lesson)
    return lesson, "advanced"


def end_lesson(notes=""):
    """学生主动 /done。返回被结束的 topic（可能 None）。"""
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
    """/cancel：直接放弃，不记录。"""
    if os.path.exists(LESSON_FILE):
        try:
            os.remove(LESSON_FILE)
        except OSError:
            pass


def render_lesson_summary(lesson):
    """把当前课渲染成几行可读文本，用于 /lesson 无参时打印，以及塞进 system prompt。"""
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
        lines.append("进度：第 1 轮（AI 还没定总轮数，等它在本轮开头给出 [[LESSON_PLAN: ...]]）")
    notes = lesson.get("notes", "")
    if notes:
        lines.append(f"备注：{notes}")
    return "\n".join(lines)


def lesson_prompt_block(lesson):
    """给 system prompt 用的紧凑版（比 render_lesson_summary 再短一点）。"""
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
            "本轮开头必须给出下面这行（独占一行），然后按【跨轮教学】stage 1 的规矩讲：",
            '[[LESSON_PLAN: {"totalRounds": 3, "plan": ["概念与反例", "最小可跑代码", "练习与验收"]}]]',
            "（totalRounds 你自己定，2~5 之间；plan 每一项对应一轮要讲什么）",
        ]
    notes = lesson.get("notes", "")
    if notes:
        lines.append(f"学生备注：{notes}")
    return "\n".join(lines)