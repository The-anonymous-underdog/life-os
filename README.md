# Life OS

Streamlit 应用，用来记录消耗品、清洁状态和日常习惯，查看变化及操作记录。

    python -m pip install -r requirements.txt
    python -m streamlit run app.py

首次打开后可从侧栏添加示例物品「洗面奶」，初始用量设为 100，每日衰退量设为 2。日常记录保存在工作目录的 lifeos_data.json 和 lifeos_log.json。AI 建议为可选功能。启用时设置 DEEPSEEK_API_KEY，或在侧栏输入本次会话使用的密钥。
