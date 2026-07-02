"""亚马逊广告搜索词报告自动否词助手 —— Streamlit 主程序。

使用方法:
    1. pip install -r requirements.txt
    2. streamlit run app.py
    3. 浏览器打开提示的地址,上传报告即可。
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

import core
import ai_analyzer


st.set_page_config(page_title="亚马逊广告否词助手", page_icon="🛒", layout="wide")

st.title("🛒 亚马逊广告自动否词助手")
st.caption("上传「搜索词报告」,自动找出烧钱不转化的词,一键导出否词清单。本地运行,数据不上传。")

# ---------- 侧边栏:规则参数 ----------
st.sidebar.header("⚙️ 否词规则设置")
st.sidebar.caption("不懂就保持默认,先跑一遍看效果,再按需调。")

min_spend = st.sidebar.number_input(
    "① 0订单词花费下限",
    min_value=0.0, value=5.0, step=1.0,
    help="花费达到这个值、还0订单的搜索词,会被建议否定。"
)
max_acos = st.sidebar.number_input(
    "② ACOS 上限",
    min_value=0.1, value=2.0, step=0.1,
    help="2.0 = 200%。有订单但 ACOS 超过此值(亏本)的词,建议词组否定。"
)
min_clicks = st.sidebar.number_input(
    "③ 低转化的最小点击数",
    min_value=1, value=10, step=1,
    help="点击数达到这个值还几乎不出单,才判断为低转化。"
)
min_cr = st.sidebar.number_input(
    "④ 最低可接受转化率",
    min_value=0.0, max_value=1.0, value=0.05, step=0.01,
    help="0.05 = 5%。转化率低于此值且符合其他条件则否。"
)

params = {
    'min_spend_zero_order': float(min_spend),
    'max_acos': float(max_acos),
    'min_clicks_low_cr': int(min_clicks),
    'min_cr': float(min_cr),
}

# ---------- 侧边栏:AI 设置 ----------
st.sidebar.divider()
st.sidebar.header("🤖 AI 辅助审核")
st.sidebar.caption("用 AI 对规则结果做二次判断,降低误否率。")

use_ai = st.sidebar.checkbox("启用 AI 审核", value=False,
    help="勾选后,规则筛出的候选词会交给 AI 逐一审核,判断是否真的该否。")

api_key = ""
api_base_url = "https://api.deepseek.com"
model_name = "deepseek-chat"

if use_ai:
    api_key = st.sidebar.text_input(
        "DeepSeek API Key",
        type="password",
        placeholder="sk-xxxxxxxxxxxxxxxx",
        help="在 platform.deepseek.com 注册后获取。Key 仅本地使用,不会上传。"
    )
    with st.sidebar.expander("高级设置(一般不用改)"):
        api_base_url = st.text_input("API 地址", value="https://api.deepseek.com")
        model_name = st.text_input("模型名称", value="deepseek-chat")

# ---------- 上传 ----------
uploaded = st.file_uploader(
    "📤 上传亚马逊搜索词报告(CSV 或 Excel)",
    type=['csv', 'xlsx', 'xls'],
    help="从亚马逊后台「广告 → 报告 → 搜索词报告」下载。"
)

if uploaded is None:
    st.info("👈 请先上传一份广告报告文件。")
    st.stop()

# 解析
try:
    df = core.parse_report(uploaded.getvalue(), uploaded.name)
except ValueError as e:
    st.error(f"❌ 文件解析失败:{e}")
    st.stop()
except Exception as e:
    st.error(f"❌ 读取文件出错:{e}")
    st.stop()

st.success(
    f"✅ 解析成功!共 {len(df)} 行数据,覆盖 "
    f"{df['campaign_name'].nunique()} 个广告活动、"
    f"{df['search_term'].nunique()} 个搜索词。"
)

# 分析
suggestions = core.analyze(df, params)

# AI 二次审核
ai_enabled = use_ai and api_key.strip()
if ai_enabled and len(suggestions) > 0:
    with st.spinner("🤖 AI 正在审核候选否词..."):
        progress_bar = st.progress(0, "正在调用 DeepSeek API...")
        status_text = st.empty()

        def progress_cb(batch_no, total, done, grand_total):
            pct = done / grand_total if grand_total else 0
            progress_bar.progress(pct,
                f"AI 审核中:第 {batch_no}/{total} 批,已审核 {done}/{grand_total} 个词")
            status_text.caption(f"第 {batch_no}/{total} 批完成")

        try:
            suggestions = ai_analyzer.analyze_candidates(
                suggestions, api_key, api_base_url, model_name,
                progress_callback=progress_cb,
            )
            progress_bar.progress(1.0, "AI 审核完成!")
            status_text.empty()
            st.success(
                f"✅ AI 审核完成! "
                f"确认否定 {(suggestions['ai_judgment']=='confirm').sum()} 个, "
                f"推翻规则 {(suggestions['ai_judgment']=='override').sum()} 个, "
                f"需用户判断 {(suggestions['ai_judgment']=='uncertain').sum()} 个。"
            )
        except ValueError as e:
            st.error(f"❌ AI 调用失败:{e}")
            ai_enabled = False
        except Exception as e:
            st.error(f"❌ AI 分析出错:{e}")
            ai_enabled = False

# ---------- 数据看板 ----------
st.header("📊 数据总览")
total_spend = float(df['spend'].sum())
total_sales = float(df['sales'].sum())
total_orders = int(df['orders'].sum())
total_clicks = int(df['clicks'].sum())
waste_spend = float(suggestions['spend'].sum()) if len(suggestions) else 0.0
waste_ratio = (waste_spend / total_spend) if total_spend > 0 else 0.0

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("总花费", f"{total_spend:,.0f}")
c2.metric("总销售额", f"{total_sales:,.0f}")
c3.metric("总订单", f"{total_orders:,}")
c4.metric("整体 ACOS", f"{(total_spend/total_sales):.1%}" if total_sales > 0 else "—")
c5.metric(
    "建议否掉的浪费金额",
    f"{waste_spend:,.0f}",
    f"占总花费 {waste_ratio:.0%}",
    help="符合否词规则的搜索词合计花费,否掉后预计可省下这部分预算。"
)

st.divider()

# ---------- 否词建议 ----------
st.header("🚫 否词建议")
if len(suggestions) == 0:
    st.warning("当前规则下没有需要否定的搜索词。可以调低侧边栏的阈值(比如①②)再试一次。")
    st.stop()

st.caption(
    f"共发现 **{len(suggestions)}** 个建议否定的搜索词,覆盖 "
    f"**{suggestions['campaign_name'].nunique()}** 个广告活动。"
    "按广告活动从浪费最多到最少排序,点击展开看明细。"
)

# 按广告活动汇总
camp_summary = suggestions.groupby('campaign_name').agg(
    建议否词数=('search_term', 'count'),
    浪费金额=('spend', 'sum'),
    浪费订单损失=('orders', 'sum'),
).reset_index().sort_values('浪费金额', ascending=False).reset_index(drop=True)

# 汇总总览表(一眼看出哪个活动最该处理)
st.subheader("📋 各广告活动浪费总览")
if ai_enabled:
    camp_show = camp_summary.copy()
    camp_show['浪费金额'] = camp_show['浪费金额'].round(2)
    # 加入 AI 统计
    ai_stats = suggestions.groupby('campaign_name').agg(
        AI确认=('ai_judgment', lambda x: (x == 'confirm').sum()),
        AI推翻=('ai_judgment', lambda x: (x == 'override').sum()),
        需判断=('ai_judgment', lambda x: (x == 'uncertain').sum()),
    ).reset_index()
    camp_show = camp_show.merge(ai_stats, on='campaign_name', how='left').fillna(0)
    for c in ['AI确认', 'AI推翻', '需判断']:
        camp_show[c] = camp_show[c].astype(int)
    camp_show = camp_show.rename(columns={'campaign_name': '广告活动名称'})
    # 按浪费金额排序
    camp_show = camp_show.sort_values('浪费金额', ascending=False).reset_index(drop=True)
else:
    camp_show = camp_summary.copy()
    camp_show['浪费金额'] = camp_show['浪费金额'].round(2)
    camp_show = camp_show.rename(columns={'campaign_name': '广告活动名称'})
st.dataframe(camp_show, use_container_width=True, hide_index=True, height=min(260, len(camp_show)*36+40))

st.divider()

# 按广告活动分组展开查看明细
st.subheader("📂 按广告活动分级查看(点击展开)")

for _, camp in camp_summary.iterrows():
    camp_name = camp['campaign_name']
    waste = camp['浪费金额']
    count = int(camp['建议否词数'])
    camp_sug = suggestions[suggestions['campaign_name'] == camp_name]

    # 折叠面板:广告活动级别
    with st.expander(
        f"📢 {camp_name}  —  浪费 ¥{waste:,.0f} / {count} 个词",
        expanded=False,
    ):
        # 该活动下按广告组汇总
        adg_summary = camp_sug.groupby('ad_group_name').agg(
            词数=('search_term', 'count'),
            浪费=('spend', 'sum'),
        ).reset_index().sort_values('浪费', ascending=False)
        adg_summary['浪费'] = adg_summary['浪费'].round(2)

        st.caption(f"**{len(adg_summary)} 个广告组,按浪费金额排序:**")

        for _, adg in adg_summary.iterrows():
            adg_name = adg['ad_group_name']
            adg_waste = adg['浪费']
            adg_count = int(adg['词数'])
            adg_sug = camp_sug[camp_sug['ad_group_name'] == adg_name]

            # 广告组折叠面板
            with st.expander(
                f"📁 {adg_name}  —  浪费 ¥{adg_waste:,.0f} / {adg_count} 个词",
                expanded=False,
            ):
                if ai_enabled:
                    # AI 模式:显示规则+AI 对比
                    show = pd.DataFrame({
                        '搜索词': adg_sug['search_term'],
                        '规则判断': adg_sug['建议否定类型'],
                        'AI判断': adg_sug['ai_judgment'].map({
                            'confirm': '✅确认否定',
                            'override': '↩️推翻规则',
                            'change_type': '🔄改类型',
                            'uncertain': '⚠️待判断',
                        }),
                        'AI理由': adg_sug['ai_reason'],
                        '最终建议': adg_sug['final_neg_type'],
                        '状态': adg_sug['final_status'],
                        '花费': adg_sug['spend'].round(2),
                        '销售额': adg_sug['sales'].round(2),
                        '订单': adg_sug['orders'].astype(int),
                        'ACOS': adg_sug['acos'].apply(core._fmt_acos),
                        '点击': adg_sug['clicks'].astype(int),
                        '触发规则': adg_sug['触发规则'],
                    }).sort_values('花费', ascending=False)
                else:
                    show = pd.DataFrame({
                        '搜索词': adg_sug['search_term'],
                        '建议否定类型': adg_sug['建议否定类型'],
                        '花费': adg_sug['spend'].round(2),
                        '销售额': adg_sug['sales'].round(2),
                        '订单': adg_sug['orders'].astype(int),
                        'ACOS': adg_sug['acos'].apply(core._fmt_acos),
                        '点击': adg_sug['clicks'].astype(int),
                        '展示': adg_sug['impressions'].astype(int),
                        '触发规则': adg_sug['触发规则'],
                    }).sort_values('花费', ascending=False)
                st.dataframe(show, use_container_width=True, height=300, hide_index=True)

        # 单活动导出按钮
        camp_export = core.build_export(camp_sug)
        camp_csv = camp_export.to_csv(index=False).encode('utf-8-sig')
        st.download_button(
            f"⬇️ 下载「{camp_name}」的否词清单",
            data=camp_csv,
            file_name=f"negative_{camp_name[:30]}.csv",
            mime="text/csv",
            key=f"dl_{camp_name}",
        )

# ---------- 导出 ----------
st.header("💾 全部导出")
export_df = core.build_export(suggestions)
if ai_enabled:
    export_df['AI判断'] = suggestions['ai_judgment'].map({
        'confirm': '确认否定', 'override': '推翻规则',
        'change_type': '改类型', 'uncertain': '待判断',
    })
    export_df['AI理由'] = suggestions['ai_reason']
    export_df['日语含义'] = suggestions['ai_jp_meaning']
    export_df['最终建议'] = suggestions['final_neg_type']
    export_df['最终状态'] = suggestions['final_status']
csv_bytes = export_df.to_csv(index=False).encode('utf-8-sig')

st.download_button(
    "⬇️ 下载全部否词建议 CSV(Excel 可直接打开)",
    data=csv_bytes,
    file_name="negative_keywords_suggestion.csv",
    mime="text/csv",
)
st.caption(
    "💡 用法:下载后用 Excel 打开 → 确认无误 → 去亚马逊后台对应广告活动 → "
    "「否定关键词」里手动添加。也可以在上方单个广告活动里单独下载。"
)
