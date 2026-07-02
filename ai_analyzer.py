"""AI 辅助否词分析 —— DeepSeek API 集成。

工作流程:
1. 规则引擎先筛出候选否词
2. AI 对每个候选词做二次审核,判断是否该否、给理由
3. 最终输出:确认否定 / 推翻规则 / 改否定类型 / 标记可疑

API 兼容 OpenAI 格式,也可切换其他模型。
"""
from __future__ import annotations

import json
import time
from typing import Any

import pandas as pd


# 默认配置
DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
MAX_RETRIES = 3
BATCH_SIZE = 20  # 每批发送多少个词给 AI 审核


def _build_system_prompt() -> str:
    """构建系统提示词,让 AI 扮演亚马逊广告专家。"""
    return """你是亚马逊日本站广告投放专家,精通日语搜索词分析和PPC否词策略。

你的任务:审核规则引擎标记的"候选否词",做出最终判断。

## 判断标准(按优先级):
1. **语义相关性**:搜索词与广告产品是否相关?完全不相关的品类词/品牌名 → 否定
2. **⚠️ ASIN码特殊处理**:搜索词是ASIN码(如B0XXXXXX)时,很可能是ASIN定位广告(商品投放),
   不要直接判为"不相关"。请按常规规则判断(花费/订单/ACOS),不要因为它是ASIN就否定。
3. **购买意图**:搜索词是否有购买意图?纯信息查询(如"xxとは""xx やり方")→ 否定
4. **误判保护**:这个搜索词是否可能是新品/季节性产品的长尾机会?→ 保留观察
5. **否定类型**:精确否定(单个词)还是词组否定(含该词的所有变体)

## 输出格式(严格JSON,不要markdown代码块):
{"judgment": "confirm"|"override"|"change_type"|"uncertain",
 "suggested_neg_type": "精确否定"|"词组否定"|"不否定",
 "reason": "用中文简要说明判断理由(30字以内)",
 "search_term_jp_meaning": "如果搜索词是日语,解释其含义(可为空)"}

- confirm:同意规则判断,确认否定
- override:推翻规则,这个词不该否(如误判的高潜力长尾词)
- change_type:同意否定,但建议改否定类型(如精确→词组)
- uncertain:拿不准,交给用户自己判断"""


def _build_user_prompt(batch: list[dict]) -> str:
    """构建单批次的用户提示词。"""
    lines = ["请审核以下候选否词,对每个词给出判断:\n"]
    for i, item in enumerate(batch, 1):
        lines.append(
            f"{i}. 搜索词:「{item['search_term']}」 | "
            f"广告活动:「{item['campaign_name']}」 | "
            f"广告组:「{item['ad_group_name']}」 | "
            f"花费:¥{item['spend']:.0f} | "
            f"点击:{item['clicks']} | "
            f"订单:{item['orders']} | "
            f"销售额:¥{item['sales']:.0f} | "
            f"规则触发原因:「{item['reason']}」"
        )
    lines.append("\n请对每个词逐一给出JSON判断,用换行分隔。")
    return "\n".join(lines)


def _call_deepseek(
    api_key: str,
    messages: list[dict],
    base_url: str = DEFAULT_BASE_URL,
    model: str = DEFAULT_MODEL,
) -> str:
    """调用 DeepSeek API(兼容 OpenAI 格式)。"""
    import urllib.request
    import urllib.error

    url = f"{base_url.rstrip('/')}/v1/chat/completions"
    payload = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": 0.3,
        "max_tokens": min(4096, 200 * len(messages[-1]["content"].split("\n"))),
    }).encode("utf-8")

    req = urllib.request.Request(url, data=payload)
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {api_key}")

    for attempt in range(MAX_RETRIES):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                return body["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            if e.code == 401:
                raise ValueError(f"API Key 无效,请检查。详情:{err_body[:200]}")
            if e.code == 429:
                if attempt < MAX_RETRIES - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise ValueError(f"API 请求过于频繁,请稍后重试。{err_body[:200]}")
            raise ValueError(f"API 请求失败(HTTP {e.code}):{err_body[:200]}")
        except urllib.error.URLError as e:
            if attempt < MAX_RETRIES - 1:
                time.sleep(1)
                continue
            raise ValueError(f"网络连接失败:{e}")
    raise ValueError("重试次数耗尽,API 调用失败。")


def _parse_ai_response(text: str, expected_count: int) -> list[dict]:
    """解析 AI 返回的文本,提取每行的 JSON 判断。"""
    results = []
    for line in text.strip().split("\n"):
        line = line.strip()
        if not line:
            continue
        # 尝试找到 JSON 对象
        start = line.find("{")
        end = line.rfind("}")
        if start == -1 or end == -1:
            continue
        try:
            obj = json.loads(line[start:end + 1])
            if "judgment" in obj:
                results.append(obj)
        except json.JSONDecodeError:
            continue
    # 如果行解析不够,尝试整体解析
    if len(results) < expected_count:
        try:
            # 尝试作为 JSON 数组
            arr = json.loads(text.strip())
            if isinstance(arr, list):
                results = [r for r in arr if "judgment" in r]
        except (json.JSONDecodeError, AttributeError):
            pass
    return results


def analyze_candidates(
    suggestions: pd.DataFrame,
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    model: str = DEFAULT_MODEL,
    progress_callback: Any = None,
) -> pd.DataFrame:
    """对规则引擎筛出的候选否词做 AI 二次审核。

    返回在原 suggestions 基础上新增以下列:
        ai_judgment: confirm / override / change_type / uncertain
        ai_suggested_neg_type: AI 建议的否定类型
        ai_reason: AI 判断理由
        ai_jp_meaning: 日语搜索词含义(如有)
        final_neg_type: 最终否定类型(合并规则+AI)
        final_status: 最终状态(建议否定 / 保留观察 / 用户判断)
    """
    if not api_key or not api_key.strip():
        raise ValueError("请先输入 DeepSeek API Key。")

    system_prompt = _build_system_prompt()

    # 准备候选词数据
    candidates = []
    for _, row in suggestions.iterrows():
        candidates.append({
            "search_term": row["search_term"],
            "campaign_name": row["campaign_name"],
            "ad_group_name": row["ad_group_name"],
            "spend": float(row["spend"]),
            "clicks": int(row["clicks"]),
            "orders": int(row["orders"]),
            "sales": float(row["sales"]),
            "reason": row["触发规则"],
        })

    # 分批处理
    all_results = []
    total_batches = (len(candidates) + BATCH_SIZE - 1) // BATCH_SIZE

    for batch_idx in range(total_batches):
        start = batch_idx * BATCH_SIZE
        end = min(start + BATCH_SIZE, len(candidates))
        batch = candidates[start:end]

        if progress_callback:
            progress_callback(batch_idx + 1, total_batches, start, len(candidates))

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": _build_user_prompt(batch)},
        ]

        try:
            raw = _call_deepseek(api_key, messages, base_url, model)
            parsed = _parse_ai_response(raw, len(batch))
            # 如果解析结果不够,补默认值
            while len(parsed) < len(batch):
                parsed.append({
                    "judgment": "uncertain",
                    "suggested_neg_type": suggestions.iloc[start + len(parsed)]["建议否定类型"],
                    "reason": "AI 未返回有效判断,请人工确认",
                    "search_term_jp_meaning": "",
                })
            all_results.extend(parsed[:len(batch)])
        except Exception as e:
            # 单批失败,该批全部标记为 uncertain
            for _ in range(len(batch)):
                all_results.append({
                    "judgment": "uncertain",
                    "suggested_neg_type": "不否定",
                    "reason": f"AI 调用失败:{str(e)[:50]}",
                    "search_term_jp_meaning": "",
                })

    # 合并结果
    df = suggestions.copy()
    df["ai_judgment"] = [r.get("judgment", "uncertain") for r in all_results]
    df["ai_suggested_neg_type"] = [r.get("suggested_neg_type", "") for r in all_results]
    df["ai_reason"] = [r.get("reason", "") for r in all_results]
    df["ai_jp_meaning"] = [r.get("search_term_jp_meaning", "") for r in all_results]

    # 最终判断:合并规则和 AI
    def _final(row):
        j = row["ai_judgment"]
        if j == "confirm":
            return row["ai_suggested_neg_type"] or row["建议否定类型"], "建议否定"
        elif j == "override":
            return "不否定", "保留观察"
        elif j == "change_type":
            return row["ai_suggested_neg_type"] or row["建议否定类型"], "建议否定"
        else:  # uncertain
            return row["建议否定类型"], "用户判断"

    finals = df.apply(_final, axis=1)
    df["final_neg_type"] = [f[0] for f in finals]
    df["final_status"] = [f[1] for f in finals]

    return df