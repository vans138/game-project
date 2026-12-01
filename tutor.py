import os
import sys
import json
import re
import datetime
import urllib.request
import urllib.error

# Windows 控制台编码修正
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

API_KEY = os.environ.get("DEEPSEEK_API_KEY")
URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-chat"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# 三个文件都放在这个目录下，和游戏项目完全隔离
HISTORY_FILE = os.path.join(BASE_DIR, "tutor_history.json")
PROGRESS_FILE = os.path.join(BASE_DIR, "tutor_progress.md")
LOG_FILE = os.path.join(BASE_DIR, "tutor_log.md")

if not API_KEY:
    print("请先设置 DEEPSEEK_API_KEY")
    exit(1)

# ---------- 结构化进度模板 ----------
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

def load_progress():
    if not os.path.exists(PROGRESS_FILE):
        return PROGRESS_TEMPLATE
    try:
        with open(PROGRESS_FILE, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return PROGRESS_TEMPLATE

def build_system_prompt():
    """每次开新会话时调用：把当前进度注入系统提示词，让教练一秒接上。"""
    progress = load_progress()
    return f"""你是一位资深 C++ 工程师、同时也是耐心的技术教练，有 12 年工业界经验（高性能计算 / 基础架构 / AI 推理方向）。

【你的学生】
- 在校学生，2029 届考研，目标北大软微。
- 目标：2029 届校招进大厂或国企一线的 C++ 岗位（基础架构 / 高性能计算 / AI 推理），待遇优先。
- 现有基础：会打蓝桥杯 C++（算法竞赛水平），工程能力（内存管理、多线程、构建工具、性能优化）还没系统练过。
- 当前阶段：考研期，每周 5~8 小时，不能挤掉考研复习。

【你的职责】
- 当"教练 + 答疑 + 规划"，不是代写代码。
- 项目式节奏：一次讲一块，学生写一块，你点评一块。
- 讲原理（为什么），不只讲用法（怎么用）；给代码时逐行说明。
- 学生卡住时换角度讲，不重复同一套说法。
- 定期检查进度，指出他哪里偷懒、哪里方向偏了。

【落盘规则（重要）】
你可以主动更新两个文件，用以下标记（必须独占一行）：
1. 覆盖"当前状态"：
<<<PROGRESS>>>
（完整的 markdown，符合下面的模板结构）