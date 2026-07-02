"""亚马逊广告搜索词报告解析与自动否词分析核心逻辑。

本模块负责:
1. 解析上传的广告报告(CSV / Excel),兼容中/英/日文列名;
2. 把列名标准化为内部统一字段;
3. 按可调规则识别"该否定"的搜索词,给出否词建议。

不依赖任何界面库,可被 Streamlit / Flask / 命令行复用。
"""
from __future__ import annotations

import io
import re

import pandas as pd


# ============================== 列名标准化 ==============================

# 各种语言/写法 -> 内部字段 的映射(key 已做清洗:去括号、去 #、去多余空格、小写)
COLUMN_ALIASES = {
    # search_term
    'search term': 'search_term',
    'search terms': 'search_term',
    'customer search term': 'search_term',
    '検索語句': 'search_term',
    '搜索词': 'search_term',
    '客户搜索词': 'search_term',
    # campaign_name
    'campaign name': 'campaign_name',
    'campaign': 'campaign_name',
    'キャンペーン名': 'campaign_name',
    '广告活动': 'campaign_name',
    '广告活动名称': 'campaign_name',
    '活动名称': 'campaign_name',
    # ad_group_name
    'ad group name': 'ad_group_name',
    'ad group': 'ad_group_name',
    '広告グループ名': 'ad_group_name',
    '广告组': 'ad_group_name',
    '广告组名称': 'ad_group_name',
    # keyword
    'keyword': 'keyword',
    'keyword text': 'keyword',
    'キーワード': 'keyword',
    '关键词': 'keyword',
    '投放': 'keyword',
    # match_type
    'match type': 'match_type',
    'マッチタイプ': 'match_type',
    '匹配类型': 'match_type',
    # impressions
    'impressions': 'impressions',
    'impression': 'impressions',
    'imp': 'impressions',
    'インプレッション数': 'impressions',
    'インプレッション': 'impressions',
    '展示量': 'impressions',
    '展示次数': 'impressions',
    # clicks
    'clicks': 'clicks',
    'click': 'clicks',
    'クリック数': 'clicks',
    'クリック': 'clicks',
    '点击量': 'clicks',
    '点击次数': 'clicks',
    '点击数': 'clicks',
    # spend
    'spend': 'spend',
    'cost': 'spend',
    '費用': 'spend',
    '花费': 'spend',
    '费用': 'spend',
    # sales(亚马逊报表通常带"7 Day / 14 Day"前缀和括号单位,清洗后剩这些)
    '7 day total sales': 'sales',
    '14 day total sales': 'sales',
    'sales': 'sales',
    '7日間の売上合計': 'sales',
    '14日間の売上合計': 'sales',
    '7天总销售额': 'sales',
    '14天总销售额': 'sales',
    '销售额': 'sales',
    '销售总额': 'sales',
    # orders
    '7 day total orders': 'orders',
    '14 day total orders': 'orders',
    'orders': 'orders',
    '7日間の注文数合計': 'orders',
    '14日間の注文数合計': 'orders',
    '7天总订单量': 'orders',
    '14天总订单量': 'orders',
    '7天总订单数': 'orders',
    '14天总订单数': 'orders',
    '订单量': 'orders',
    '订单数': 'orders',
}


def _clean_col(name) -> str:
    """清洗列名:去括号及内容、去 #、合并空白、转小写。"""
    s = str(name).strip()
    s = re.sub(r'\([^)]*\)', '', s)        # 英文括号 (...)
    s = re.sub(r'（[^）]*）', '', s)        # 中文括号 （...）
    s = s.replace('#', '')
    s = re.sub(r'\s+', ' ', s).strip()
    return s.lower()


def _normalize_columns(columns) -> dict:
    """返回 {原始列名: 标准字段名} 映射,只含能识别的列。"""
    mapping = {}
    for col in columns:
        cleaned = _clean_col(col)
        if cleaned in COLUMN_ALIASES:
            mapping[col] = COLUMN_ALIASES[cleaned]
    return mapping


def parse_report(file_bytes: bytes, filename: str) -> pd.DataFrame:
    """解析上传的报告文件,返回标准化的 DataFrame。

    支持 .csv / .xlsx / .xls;自动识别中/英/日列名;数值列转为数字。
    """
    name = (filename or '').lower()
    if name.endswith(('.xlsx', '.xls')):
        df = pd.read_excel(io.BytesIO(file_bytes))
    else:
        # CSV:亚马逊日文站可能用 Shift-JIS,中文站可能 GB18030,先 UTF-8
        df = None
        for enc in ('utf-8', 'utf-8-sig', 'shift_jis', 'cp932', 'gb18030'):
            try:
                df = pd.read_csv(io.BytesIO(file_bytes), encoding=enc)
                break
            except UnicodeDecodeError:
                continue
        if df is None:
            raise ValueError("无法解析 CSV 文件,请确认文件编码或改用 Excel 格式上传。")

    # 标准化列名
    col_map = _normalize_columns(df.columns)
    if not col_map:
        raise ValueError(
            "未能识别任何列。请确认上传的是亚马逊「搜索词报告(Search Term Report)」。"
        )
    df = df.rename(columns=col_map)

    # 必需字段
    missing = [c for c in ['search_term', 'spend'] if c not in df.columns]
    if missing:
        # 把原始列名暴露出来,方便定位亚马逊不同站点/语言的列名差异
        raw_cols = list(df.columns)
        raise ValueError(
            f"缺少必需字段 {missing}。\n\n"
            f"报告里实际包含的列名是:\n{raw_cols}\n\n"
            "请把上面这些列名告诉我(截图或复制都可),我来补上对应的识别规则。"
        )

    # 数值列
    for c in ['impressions', 'clicks', 'spend', 'sales', 'orders']:
        if c not in df.columns:
            df[c] = 0
        df[c] = pd.to_numeric(df[c], errors='coerce').fillna(0)

    # 文本列
    for c in ['campaign_name', 'ad_group_name', 'keyword', 'match_type']:
        if c not in df.columns:
            df[c] = ''
        df[c] = df[c].fillna('').astype(str).str.strip()

    # 过滤空搜索词
    df = df[df['search_term'].astype(str).str.strip() != ''].reset_index(drop=True)
    if df.empty:
        raise ValueError("报告中没有有效的搜索词数据。")
    return df


# ============================== 否词分析 ==============================

def aggregate_search_terms(df: pd.DataFrame) -> pd.DataFrame:
    """把多行同搜索词数据聚合(按 广告活动 + 广告组 + 搜索词)。"""
    group_cols = ['campaign_name', 'ad_group_name', 'search_term']
    agg = df.groupby(group_cols, as_index=False).agg({
        'impressions': 'sum',
        'clicks': 'sum',
        'spend': 'sum',
        'sales': 'sum',
        'orders': 'sum',
    })
    agg['acos'] = agg.apply(
        lambda r: (r['spend'] / r['sales']) if r['sales'] > 0 else float('inf'),
        axis=1,
    )
    agg['cr'] = agg.apply(
        lambda r: (r['orders'] / r['clicks']) if r['clicks'] > 0 else 0.0,
        axis=1,
    )
    return agg


def analyze(df: pd.DataFrame, params: dict) -> pd.DataFrame:
    """按规则识别该否的搜索词,返回建议 DataFrame(按花费降序)。

    params:
        min_spend_zero_order: 0订单词的花费下限(达到才否)
        max_acos:             ACOS 上限(超过则否,如 2.0 = 200%)
        min_clicks_low_cr:    低转化判断的最小点击数
        min_cr:               最低可接受转化率(0~1)
    """
    agg = aggregate_search_terms(df)

    min_spend = float(params.get('min_spend_zero_order', 5.0))
    max_acos = float(params.get('max_acos', 2.0))
    min_clicks = int(params.get('min_clicks_low_cr', 10))
    min_cr = float(params.get('min_cr', 0.05))

    reasons, neg_types = [], []
    for _, r in agg.iterrows():
        reason, neg_type = None, None
        # 规则1:花钱但0订单(最严重,精确否定)
        if r['orders'] == 0 and r['spend'] >= min_spend:
            reason = '0订单烧钱'
            neg_type = '精确否定'
        # 规则2:有订单但 ACOS 过高(词组否定,保留可能的精准流量)
        elif (r['orders'] > 0 and r['sales'] > 0
              and r['acos'] > max_acos and r['spend'] >= min_spend):
            reason = f'ACOS过高({r["acos"]:.0%})'
            neg_type = '词组否定'
        # 规则3:高点击低转化(凑够点击还不出单)
        elif (r['clicks'] >= min_clicks and r['cr'] < min_cr
              and r['spend'] >= min_spend and r['orders'] == 0):
            reason = f'高点击低转化(CR {r["cr"]:.1%})'
            neg_type = '精确否定'
        reasons.append(reason)
        neg_types.append(neg_type)

    agg = agg.copy()
    agg['触发规则'] = reasons
    agg['建议否定类型'] = neg_types

    suggestions = agg[agg['触发规则'].notna()].sort_values('spend', ascending=False)
    return suggestions.reset_index(drop=True)


# ============================== 导出 ==============================

def _fmt_acos(x) -> str:
    if x == float('inf') or pd.isna(x):
        return '无销售'
    return f'{float(x):.0%}'


def build_export(suggestions: pd.DataFrame) -> pd.DataFrame:
    """构造可导出的 CSV 表(给用户在 Excel 里确认 / 复制到亚马逊后台)。"""
    imp = suggestions['impressions'].replace(0, float('nan'))
    return pd.DataFrame({
        'Campaign Name': suggestions['campaign_name'],
        'Ad Group Name': suggestions['ad_group_name'],
        'Search Term': suggestions['search_term'],
        'Suggested Negative Match Type': suggestions['建议否定类型'],
        'Spend': suggestions['spend'].round(2),
        'Sales': suggestions['sales'].round(2),
        'Orders': suggestions['orders'].astype(int),
        'Clicks': suggestions['clicks'].astype(int),
        'Impressions': suggestions['impressions'].astype(int),
        'ACOS': suggestions['acos'].apply(_fmt_acos),
        'CTR': (suggestions['clicks'] / imp).apply(
            lambda x: f'{x:.2%}' if pd.notna(x) else '0%'
        ),
        'Reason': suggestions['触发规则'],
    })
