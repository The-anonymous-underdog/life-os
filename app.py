import streamlit as st
from datetime import datetime, timedelta, date
import copy
import json
import os
from collections import defaultdict
from openai import OpenAI
import pandas as pd

# ==================== 持久化文件 ====================
LOG_FILE = "lifeos_log.json"
DATA_FILE = "lifeos_data.json"

# ==================== 日志系统 ====================
def load_logs():
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []

def save_logs(logs):
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        json.dump(logs, f, ensure_ascii=False, indent=2, default=str)

def add_log(item_name, operation, change, old_value, new_value, timestamp=None):
    if timestamp is None:
        timestamp = datetime.now()
    log_entry = {
        "timestamp": timestamp.isoformat(),
        "item_name": item_name,
        "operation": operation,
        "change": change,
        "old_value": old_value,
        "new_value": new_value,
    }
    logs = load_logs()
    logs.append(log_entry)
    save_logs(logs)

# ==================== 物品数据持久化 ====================
def save_data(items, habits):
    data = {"items": [], "habits": []}
    for item in items:
        data["items"].append({
            "name": item.name,
            "category": item.category,
            "max_value": item.max_value,
            "decay_rate": item.decay_rate,
            "last_updated": item.last_updated.isoformat(),
            "current_value": item.current_value,
            "threshold_warning": item.threshold_warning,
            "threshold_critical": item.threshold_critical,
        })
    for habit in habits:
        data["habits"].append({
            "name": habit.name,
            "target_item": habit.target_item,
            "operation_type": habit.operation_type,
            "value": habit.value,
            "interval_days": habit.interval_days,
        })
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def load_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        items = []
        for d in data["items"]:
            item = Item(
                name=d["name"], category=d["category"], max_value=d["max_value"],
                decay_rate_per_day=d["decay_rate"],
                last_updated=datetime.fromisoformat(d["last_updated"]),
                current_value=d["current_value"],
                threshold_warning=d["threshold_warning"],
                threshold_critical=d["threshold_critical"],
            )
            items.append(item)
        habits = []
        for h in data.get("habits", []):
            habits.append(Habit(
                name=h["name"], target_item=h["target_item"],
                operation_type=h["operation_type"], value=h["value"],
                interval_days=h["interval_days"],
            ))
        return items, habits
    return None, None

# ==================== 物品类 ====================
class Item:
    def __init__(self, name, category, max_value, decay_rate_per_day, last_updated,
                 current_value=None, threshold_warning=20, threshold_critical=5):
        self.name = name
        self.category = category
        self.max_value = max_value
        self.decay_rate = decay_rate_per_day
        self.last_updated = last_updated
        self.threshold_warning = threshold_warning
        self.threshold_critical = threshold_critical
        self.current_value = current_value if current_value is not None else max_value

    def copy(self):
        return copy.deepcopy(self)

    def update_state(self, current_time, record_log=True):
        days_passed = (current_time - self.last_updated).days
        if days_passed > 0:
            old = self.current_value
            if self.category == "消耗品":
                self.current_value = max(0, self.current_value - days_passed * self.decay_rate)
            else:
                self.current_value = min(self.max_value, self.current_value + days_passed * self.decay_rate)
            self.last_updated = current_time
            if record_log and old != self.current_value:
                add_log(self.name, "自动衰退", abs(old - self.current_value), old, self.current_value, current_time)

    def get_percentage(self):
        return (self.current_value / self.max_value) * 100

    def get_status_text(self):
        pct = self.get_percentage()
        if self.category == "消耗品":
            if pct <= self.threshold_critical: return f"🔴 {self.name}：仅剩 {pct:.0f}%"
            elif pct <= self.threshold_warning: return f"🟡 {self.name}：剩余 {pct:.0f}%"
            else: return f"🟢 {self.name}：剩余 {pct:.0f}%"
        else:
            if pct >= 100 - self.threshold_critical: return f"🔴 {self.name}：脏污度 {pct:.0f}%"
            elif pct >= 100 - self.threshold_warning: return f"🟡 {self.name}：脏污度 {pct:.0f}%"
            else: return f"🟢 {self.name}：脏污度 {pct:.0f}%"

# ==================== 习惯类 ====================
class Habit:
    def __init__(self, name, target_item, operation_type, value, interval_days):
        self.name = name
        self.target_item = target_item
        self.operation_type = operation_type
        self.value = value
        self.interval_days = interval_days

# ==================== 规则引擎 ====================
def get_ai_suggestion_rules(items, current_time):
    urgent, warnings = [], []
    for item in items:
        pct = item.get_percentage()
        if item.category == "消耗品":
            if pct <= item.threshold_critical: urgent.append(f"立刻购买{item.name}")
            elif pct <= item.threshold_warning: warnings.append(f"近期购买{item.name}")
        else:
            if pct >= 100 - item.threshold_critical: urgent.append(f"立刻清洁{item.name}")
            elif pct >= 100 - item.threshold_warning: warnings.append(f"安排清洁{item.name}")
    hour = current_time.hour
    if urgent and hour < 22: return f"🚨 紧急：{'；'.join(urgent)}。现在就去处理。"
    elif urgent: return f"🚨 紧急：{'；'.join(urgent)}。时间已晚，明早第一件事处理。"
    elif warnings: return f"📋 提醒：{'；'.join(warnings)}。可以安排在今天空闲时。"
    else: return "✅ 所有物品状态良好。享受当下吧。"

# ==================== AI 调用 ====================
def call_ai_suggestion(items, current_time, api_key):
    client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    item_descs = []
    for item in items:
        item_descs.append(
            f"{item.name}（{item.category}）：当前 {item.current_value:.1f}/{item.max_value}，"
            f"预警阈值 {item.threshold_warning}% 紧急阈值 {item.threshold_critical}%，"
            f"每日衰退 {item.decay_rate}，上次更新 {item.last_updated}"
        )
    prompt = f"""当前时间：{current_time.strftime("%Y-%m-%d %H:%M")}
物品状态：
{chr(10).join(item_descs)}

请根据以上信息，给出最合理的行动建议。要求：
1. 指出最紧急的1-3件事。
2. 如果有冲突，给出取舍理由。
3. 用自然、鼓励的语气，不超过200字。"""
    response = client.chat.completions.create(
        model="deepseek-chat", messages=[{"role": "user", "content": prompt}], temperature=0.7,
    )
    return response.choices[0].message.content

def call_ai_prediction(items, days, api_key):
    """让 AI 基于衰退速率预测未来状态并给出预警"""
    # 模拟未来状态
    future_items = []
    for item in items:
        sim_item = copy.deepcopy(item)
        for _ in range(days):
            sim_item.update_state(sim_item.last_updated + timedelta(days=1), record_log=False)
        future_items.append(sim_item)

    item_summary = []
    for item, future in zip(items, future_items):
        item_summary.append(
            f"{item.name}：现在 {item.current_value:.1f}/{item.max_value}，{days}天后将变为 {future.current_value:.1f}/{item.max_value}"
        )

    prompt = f"""作为一个个人物品管理助手，请分析以下物品在未来{days}天后的状态变化，并给出预警和行动建议。

当前物品状态及预测：
{chr(10).join(item_summary)}

要求：
1. 指出哪些物品会在{days}天内进入紧急或预警状态。
2. 说明如果不处理可能产生的后果（例如：湿纸巾用完将无法清洁）。
3. 给出具体到天的行动时间表（比如“第3天之前购买洗发水”）。
4. 语气要亲切、有鼓励性，不超过250字。"""

    client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    response = client.chat.completions.create(
        model="deepseek-chat", messages=[{"role": "user", "content": prompt}], temperature=0.7,
    )
    return response.choices[0].message.content

# ==================== 时间模拟引擎 ====================
def simulate_forward(snapshot_items, habits, days_offset, start_time):
    sim_items = [item.copy() for item in snapshot_items]
    base_time = start_time
    for day in range(1, days_offset + 1):
        sim_time = base_time + timedelta(days=day)
        for habit in habits:
            if day % habit.interval_days == 0:
                target = next((i for i in sim_items if i.name == habit.target_item), None)
                if target:
                    old = target.current_value
                    if habit.operation_type == "消耗":
                        if target.category == "消耗品": target.current_value = max(0, target.current_value - habit.value)
                        else: target.current_value = min(target.max_value, target.current_value + habit.value)
                    elif habit.operation_type == "补充":
                        if target.category == "消耗品": target.current_value = min(target.max_value, target.current_value + habit.value)
                    elif habit.operation_type == "清洁":
                        if target.category == "清洁度": target.current_value = max(0, target.current_value - habit.value)
                    if old != target.current_value:
                        add_log(target.name, f"习惯-{habit.name}", abs(old - target.current_value), old, target.current_value, sim_time)
                    target.last_updated = sim_time
        for item in sim_items:
            days_passed = (sim_time - item.last_updated).days
            if days_passed > 0:
                if item.category == "消耗品": item.current_value = max(0, item.current_value - days_passed * item.decay_rate)
                else: item.current_value = min(item.max_value, item.current_value + days_passed * item.decay_rate)
                item.last_updated = sim_time
    return sim_items

def replay_history(items_initial_state, target_time):
    logs = load_logs()
    replay_items = [item.copy() for item in items_initial_state]
    relevant_logs = [log for log in logs if datetime.fromisoformat(log["timestamp"]) <= target_time]
    relevant_logs.sort(key=lambda x: x["timestamp"])
    for log in relevant_logs:
        item = next((i for i in replay_items if i.name == log["item_name"]), None)
        if item:
            item.current_value = log["new_value"]
            item.last_updated = datetime.fromisoformat(log["timestamp"])
    for item in replay_items:
        item.update_state(target_time, record_log=False)
    return replay_items

# ==================== 默认初始化 ====================
def create_default_items():
    now = datetime.now()
    return [
        Item("洗发水", "消耗品", 100, 1/3, now - timedelta(days=25)),
        Item("湿纸巾", "消耗品", 100, 15, now - timedelta(days=2)),
        Item("键盘", "清洁度", 100, 20, now - timedelta(days=4)),
        Item("拖鞋", "清洁度", 100, 25, now - timedelta(days=1)),
        Item("手办", "清洁度", 100, 15, now - timedelta(days=7)),
    ]

# ==================== 界面 ====================
st.set_page_config(page_title="LifeOS", page_icon="🍀", layout="wide")
st.title("🍀 LifeOS - 你的私人决策助手")

# ---- 加载持久化数据 ----
loaded_items, loaded_habits = load_data()
if loaded_items is not None:
    st.session_state['items'] = loaded_items
    st.session_state['habits'] = loaded_habits if loaded_habits else []
else:
    st.session_state['items'] = create_default_items()
    st.session_state['habits'] = []
    save_data(st.session_state['items'], st.session_state['habits'])
    if not load_logs():
        for item in st.session_state['items']:
            add_log(item.name, "初始化", 0, item.current_value, item.current_value, item.last_updated)

if 'snapshot' not in st.session_state:
    st.session_state['snapshot'] = [item.copy() for item in st.session_state['items']]
if 'initial_items' not in st.session_state:
    st.session_state['initial_items'] = [item.copy() for item in st.session_state['items']]
if 'last_reminder_date' not in st.session_state:
    st.session_state['last_reminder_date'] = None

def auto_save():
    save_data(st.session_state['items'], st.session_state['habits'])

# ---- 晚间提醒 ----
now = datetime.now()
if (now.hour == 22 and now.minute >= 30) or now.hour == 23:
    today = now.date()
    if st.session_state['last_reminder_date'] != today:
        reminder_placeholder = st.empty()
        with reminder_placeholder.container():
            st.warning("🌙 晚间检查时间！请前往「手动操作」页，逐一确认所有物品的当前状态。")
            if st.button("✅ 我已完成今晚的检查"):
                st.session_state['last_reminder_date'] = today
                st.rerun()

# ---- 侧边栏 ----
with st.sidebar:
    st.header("🔑 AI 设置")
    use_ai = st.checkbox("启用 AI 智能建议", value=False)
    api_key = os.getenv("DEEPSEEK_API_KEY", "")
    if use_ai:
        api_key = st.text_input("DeepSeek API Key", type="password", help="仅用于当前会话") or api_key
        if not api_key: st.warning("请输入有效的 API Key")
    st.divider()

    st.header("➕ 添加新物品")
    new_name = st.text_input("物品名称", placeholder="例如：洗面奶")
    new_category = st.selectbox("类别", ["消耗品", "清洁度"])
    new_max = st.number_input("总量/最大脏污度", 10, 1000, 100, 10)
    new_decay = st.number_input("每日衰退量", 0.1, 100.0, 1.0, 0.5)
    new_warning = st.slider("预警阈值（%）", 5, 50, 20)
    new_critical = st.slider("紧急阈值（%）", 1, 30, 5)
    if st.button("✅ 添加物品", use_container_width=True):
        if new_name.strip() == "":
            st.error("物品名称不能为空")
        else:
            new_item = Item(new_name, new_category, new_max, new_decay, datetime.now(),
                            current_value=new_max if new_category == "消耗品" else 0,
                            threshold_warning=new_warning, threshold_critical=new_critical)
            st.session_state['items'].append(new_item)
            st.session_state['snapshot'].append(new_item.copy())
            st.session_state['initial_items'].append(new_item.copy())
            add_log(new_name, "创建物品", 0, new_item.current_value, new_item.current_value)
            auto_save()
            st.success(f"已添加：{new_name}")
            st.rerun()

    st.divider()
    st.header("🔄 习惯管理")
    item_names = [i.name for i in st.session_state['items']]
    hab_name = st.text_input("习惯名称", placeholder="例如：定期清洁拖鞋")
    hab_item = st.selectbox("作用物品", item_names if item_names else ["无"])
    if hab_item != "无":
        target = next((i for i in st.session_state['items'] if i.name == hab_item), None)
        hab_op = st.selectbox("操作", ["消耗", "补充"] if target and target.category=="消耗品" else ["变脏", "清洁"])
    else:
        hab_op = st.selectbox("操作", ["消耗"])
    hab_value = st.number_input("每次变化量", 0.1, 100.0, 100.0, 1.0)
    hab_interval = st.number_input("每隔几天执行一次", 1, 30, 3, 1)
    if st.button("💾 保存习惯", use_container_width=True):
        if hab_name.strip() == "" or hab_item == "无":
            st.error("请填写名称并选择有效物品")
        else:
            internal_op = "消耗" if hab_op == "变脏" else hab_op
            new_habit = Habit(hab_name, hab_item, internal_op, hab_value, hab_interval)
            st.session_state['habits'].append(new_habit)
            auto_save()
            st.success(f"习惯已保存：{hab_name}")
            st.rerun()

    if st.session_state['habits']:
        st.divider()
        st.caption("已保存的习惯：")
        for h in st.session_state['habits']:
            st.caption(f"• {h.name} | {h.target_item} | 每{h.interval_days}天 | {h.value}")

    st.divider()
    st.header("⏰ 时间模拟")
    use_simulated = st.checkbox("启用模拟时间", value=False)
    if use_simulated: simulated_days = st.slider("向前/向后推几天？", -30, 60, 0, 1)
    else: simulated_days = 0

# ---- 时间处理 ----
current_time = datetime.now()
if simulated_days > 0:
    sim_items = simulate_forward(st.session_state['snapshot'], st.session_state['habits'], simulated_days, current_time)
elif simulated_days < 0:
    target_time = current_time + timedelta(days=simulated_days)
    sim_items = replay_history(st.session_state['initial_items'], target_time)
else:
    sim_items = st.session_state['items']
    for item in sim_items:
        item.update_state(current_time, record_log=True)
    st.session_state['snapshot'] = [item.copy() for item in st.session_state['items']]
    st.session_state['initial_items'] = [item.copy() for item in st.session_state['items']]

# ---- 主界面标签 ----
tab1, tab2, tab3, tab4 = st.tabs(["📊 物品状态", "✋ 手动操作", "🔄 习惯一览", "📈 数据洞察"])

# ==================== 物品状态 Tab ====================
with tab1:
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("🧴 消耗品")
        for item in [i for i in sim_items if i.category == "消耗品"]:
            cols = st.columns([4,1,1])
            cols[0].progress(item.get_percentage()/100, text=item.get_status_text())
            if not use_simulated:
                if cols[1].button("✏️", key=f"edit_{item.name}_c"):
                    st.session_state['edit_item_name'] = item.name
                if cols[2].button("🗑️", key=f"del_{item.name}_c"):
                    st.session_state['items'].remove(item)
                    st.session_state['snapshot'] = [i.copy() for i in st.session_state['items']]
                    st.session_state['initial_items'] = [i.copy() for i in st.session_state['items']]
                    add_log(item.name, "删除物品", 0, item.current_value, 0)
                    auto_save()
                    st.rerun()
    with col2:
        st.subheader("✨ 清洁状态")
        for item in [i for i in sim_items if i.category == "清洁度"]:
            cols = st.columns([4,1,1])
            cols[0].progress(item.get_percentage()/100, text=item.get_status_text())
            if not use_simulated:
                if cols[1].button("✏️", key=f"edit_{item.name}_cl"):
                    st.session_state['edit_item_name'] = item.name
                if cols[2].button("🗑️", key=f"del_{item.name}_cl"):
                    st.session_state['items'].remove(item)
                    st.session_state['snapshot'] = [i.copy() for i in st.session_state['items']]
                    st.session_state['initial_items'] = [i.copy() for i in st.session_state['items']]
                    add_log(item.name, "删除物品", 0, item.current_value, 0)
                    auto_save()
                    st.rerun()

    # 物品编辑
    if 'edit_item_name' in st.session_state and st.session_state['edit_item_name']:
        item_name = st.session_state['edit_item_name']
        target_item = next((i for i in st.session_state['items'] if i.name == item_name), None)
        if target_item:
            with st.expander(f"编辑物品：{item_name}", expanded=True):
                c1, c2 = st.columns(2)
                with c1:
                    new_cur = st.number_input("当前数值", 0.0, float(target_item.max_value), float(target_item.current_value), 1.0)
                    new_decay = st.number_input("每日衰退量", 0.1, 100.0, float(target_item.decay_rate), 0.5)
                with c2:
                    new_warn = st.slider("预警阈值（%）", 5, 50, int(target_item.threshold_warning))
                    new_crit = st.slider("紧急阈值（%）", 1, 30, int(target_item.threshold_critical))
                if st.button("💾 保存修改", key=f"save_{item_name}"):
                    old_val = target_item.current_value
                    target_item.current_value = new_cur
                    target_item.decay_rate = new_decay
                    target_item.threshold_warning = new_warn
                    target_item.threshold_critical = new_crit
                    target_item.last_updated = datetime.now()
                    st.session_state['snapshot'] = [i.copy() for i in st.session_state['items']]
                    st.session_state['initial_items'] = [i.copy() for i in st.session_state['items']]
                    if old_val != new_cur:
                        add_log(item_name, "手动编辑", abs(old_val - new_cur), old_val, new_cur)
                    auto_save()
                    del st.session_state['edit_item_name']
                    st.success(f"{item_name} 已更新")
                    st.rerun()
                if st.button("❌ 取消编辑", key=f"cancel_{item_name}"):
                    del st.session_state['edit_item_name']
                    st.rerun()

    st.divider()
    st.subheader("🤖 AI 行动建议")
    if use_ai and api_key:
        try:
            suggestion = call_ai_suggestion(sim_items, current_time + timedelta(days=simulated_days), api_key)
        except Exception as e:
            suggestion = f"AI 调用失败：{e}，已回退至规则引擎。\n\n" + get_ai_suggestion_rules(sim_items, current_time + timedelta(days=simulated_days))
    else:
        suggestion = get_ai_suggestion_rules(sim_items, current_time + timedelta(days=simulated_days))
    st.info(suggestion)

    # 预测扩展
    if use_ai and api_key:
        st.divider()
        st.subheader("🔮 AI 预测预警")
        predict_days = st.slider("预测未来几天？", 1, 14, 3, key="predict_days")
        if st.button("生成预测", key="gen_predict"):
            with st.spinner("AI 正在推演未来状态……"):
                prediction = call_ai_prediction(sim_items, predict_days, api_key)
            st.success(prediction)

# ==================== 手动操作 Tab ====================
with tab2:
    st.subheader("✋ 记录你的操作")
    if not st.session_state['items']:
        st.warning("还没有任何物品")
    else:
        op_mode = st.radio("操作方式", ["手动输入", "使用习惯"], horizontal=True)
        if op_mode == "手动输入":
            sel_name = st.selectbox("选择物品", item_names)
            sel_item = next((i for i in st.session_state['items'] if i.name == sel_name), None)
            if sel_item:
                st.write(f"当前状态：{sel_item.get_status_text()}")
                if sel_item.category == "消耗品":
                    operation = st.radio("操作类型", ["消耗（使用）", "补充（购买/添加）"], horizontal=True)
                else:
                    operation = st.radio("操作类型", ["变脏（使用）", "清洁（打扫）"], horizontal=True)
                value = st.number_input("变化量", 0.1, float(sel_item.max_value), 5.0, 1.0)
                if st.button("✅ 确认操作", use_container_width=True):
                    old_val = sel_item.current_value
                    if operation in ["消耗（使用）", "变脏（使用）"]:
                        if sel_item.category == "消耗品": sel_item.current_value = max(0, sel_item.current_value - value)
                        else: sel_item.current_value = min(sel_item.max_value, sel_item.current_value + value)
                    else:
                        if sel_item.category == "消耗品": sel_item.current_value = min(sel_item.max_value, sel_item.current_value + value)
                        else: sel_item.current_value = max(0, sel_item.current_value - value)
                    sel_item.last_updated = datetime.now()
                    st.session_state['snapshot'] = [item.copy() for item in st.session_state['items']]
                    st.session_state['initial_items'] = [item.copy() for item in st.session_state['items']]
                    add_log(sel_name, operation, value, old_val, sel_item.current_value)
                    auto_save()
                    st.success(f"已更新：{sel_item.name}")
                    st.rerun()
        else:
            if not st.session_state['habits']:
                st.info("还没有保存的习惯")
            else:
                hab_sel = st.selectbox("选择习惯", [h.name for h in st.session_state['habits']])
                h = next((h for h in st.session_state['habits'] if h.name == hab_sel), None)
                if h:
                    st.write(f"习惯详情：{h.target_item} | {h.operation_type} | {h.value}")
                    if st.button("✅ 执行此习惯", use_container_width=True):
                        t = next((i for i in st.session_state['items'] if i.name == h.target_item), None)
                        if t:
                            old_val = t.current_value
                            if h.operation_type == "消耗":
                                if t.category == "消耗品": t.current_value = max(0, t.current_value - h.value)
                                else: t.current_value = min(t.max_value, t.current_value + h.value)
                            elif h.operation_type == "补充":
                                if t.category == "消耗品": t.current_value = min(t.max_value, t.current_value + h.value)
                            elif h.operation_type == "清洁":
                                if t.category == "清洁度": t.current_value = max(0, t.current_value - h.value)
                            t.last_updated = datetime.now()
                            st.session_state['snapshot'] = [item.copy() for item in st.session_state['items']]
                            st.session_state['initial_items'] = [item.copy() for item in st.session_state['items']]
                            add_log(h.target_item, f"习惯-{h.name}", h.value, old_val, t.current_value)
                            auto_save()
                            st.success(f"已执行习惯：{hab_sel}")
                            st.rerun()

# ==================== 习惯一览 Tab ====================
with tab3:
    st.subheader("🔄 所有习惯")
    if not st.session_state['habits']:
        st.info("暂无习惯")
    else:
        for h in st.session_state['habits']:
            c1, c2 = st.columns([4,1])
            c1.write(f"**{h.name}**")
            c1.caption(f"物品：{h.target_item} | 操作：{h.operation_type} | 数值：{h.value} | 周期：每{h.interval_days}天")
            if c2.button("✏️", key=f"edit_habit_{h.name}"):
                st.session_state['edit_habit_name'] = h.name
            if c2.button("🗑️", key=f"del_habit_{h.name}"):
                st.session_state['habits'].remove(h)
                auto_save()
                st.rerun()

        if 'edit_habit_name' in st.session_state:
            hn = st.session_state['edit_habit_name']
            th = next((h for h in st.session_state['habits'] if h.name == hn), None)
            if th:
                with st.expander(f"编辑习惯：{hn}", expanded=True):
                    new_item = st.selectbox("作用物品", item_names, index=item_names.index(th.target_item))
                    new_op = st.selectbox("操作类型", ["消耗","补充","清洁"], index=["消耗","补充","清洁"].index(th.operation_type))
                    new_val = st.number_input("变化量", 0.1, 100.0, float(th.value), 1.0)
                    new_int = st.number_input("周期（天）", 1, 30, int(th.interval_days), 1)
                    if st.button("💾 保存修改", key=f"save_habit_{hn}"):
                        th.target_item = new_item
                        th.operation_type = new_op
                        th.value = new_val
                        th.interval_days = new_int
                        auto_save()
                        del st.session_state['edit_habit_name']
                        st.success(f"{hn} 已更新")
                        st.rerun()
                    if st.button("❌ 取消", key=f"cancel_habit_{hn}"):
                        del st.session_state['edit_habit_name']
                        st.rerun()

# ==================== 数据洞察 Tab ====================
with tab4:
    st.subheader("📈 数据可视化")

    logs = load_logs()
    if not logs:
        st.info("尚无操作记录，开始记录物品变化后这里会显示图表。")
    else:
        # 物品状态变化曲线
        st.markdown("### 物品状态历史")
        item_names_all = list(set([log["item_name"] for log in logs]))
        selected_item = st.selectbox("选择要查看的物品", item_names_all, key="viz_item")
        if selected_item:
            # 提取该物品的日志
            item_logs = [log for log in logs if log["item_name"] == selected_item]
            if item_logs:
                # 按时间排序
                item_logs.sort(key=lambda x: x["timestamp"])
                # 准备数据框
                df = pd.DataFrame(item_logs)
                df["timestamp"] = pd.to_datetime(df["timestamp"])
                df.set_index("timestamp", inplace=True)
                st.line_chart(df["new_value"], use_container_width=True)
            else:
                st.caption("该物品暂无日志数据。")

        st.divider()
        st.markdown("### 每日操作活跃度（最近30天）")
        # 过滤最近30天的日志，排除“自动衰退”
        thirty_days_ago = datetime.now() - timedelta(days=30)
        recent_logs = [log for log in logs if datetime.fromisoformat(log["timestamp"]) >= thirty_days_ago and log["operation"] != "自动衰退"]
        if recent_logs:
            # 按天统计操作次数
            day_counts = defaultdict(int)
            for log in recent_logs:
                date_str = datetime.fromisoformat(log["timestamp"]).strftime("%Y-%m-%d")
                day_counts[date_str] += 1
            date_range = pd.date_range(start=thirty_days_ago.date(), end=date.today(), freq='D')
            daily_data = {d.strftime("%Y-%m-%d"): day_counts.get(d.strftime("%Y-%m-%d"), 0) for d in date_range}
            daily_df = pd.DataFrame(list(daily_data.items()), columns=["日期", "操作次数"]).set_index("日期")
            st.bar_chart(daily_df, use_container_width=True)
        else:
            st.caption("最近30天没有手动操作或习惯执行记录。")

        st.divider()
        st.markdown("### 习惯坚持概览")
        if st.session_state['habits']:
            for habit in st.session_state['habits']:
                # 统计该习惯的执行次数
                habit_logs = [log for log in logs if log["operation"] == f"习惯-{habit.name}"]
                exec_count = len(habit_logs)
                # 最近一次执行时间
                if habit_logs:
                    last_exec = max(datetime.fromisoformat(log["timestamp"]) for log in habit_logs)
                    last_exec_str = last_exec.strftime("%Y-%m-%d")
                else:
                    last_exec_str = "从未执行"
                # 应执行次数：从创建到现在或从第一次执行到现在，简单起见用最近30天应执行次数 = 30 // interval
                expected = 30 // habit.interval_days
                progress = min(exec_count / expected, 1.0) if expected > 0 else 0
                st.text(f"📌 {habit.name}  |  目标：每{habit.interval_days}天  |  最近执行：{last_exec_str}")
                st.progress(progress, text=f"最近30天应执行{expected}次，实际{exec_count}次")
        else:
            st.caption("还没有创建任何习惯。")

if use_simulated:
    st.sidebar.warning(f"当前模拟时间：{current_time + timedelta(days=simulated_days)} （{simulated_days:+d}天）")
else:
    st.sidebar.success("当前为实时模式")
