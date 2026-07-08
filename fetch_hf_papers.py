#!/usr/bin/env python3
"""
HuggingFace Daily Papers Fetcher
从 HuggingFace Daily Papers API 获取每日热门论文
作为 alphaxiv 的补充数据源，确保不遗漏重要新论文
"""

import requests
from datetime import datetime, timedelta
import sys
import re
import glob
import os

# 配置
OBSIDIAN_VAULT = "/root/data/AGI-Frontier"
OUTPUT_BASE = f"{OBSIDIAN_VAULT}/FrontierPaper/alphaXiv解读"
HF_API_URL = "https://huggingface.co/api/daily_papers"
LOOKBACK_DAYS = 30

def get_existing_arxiv_ids():
    """获取过去N天已提取的ArXiv ID集合"""
    existing_ids = set()
    today = datetime.now().date()
    lookback_start = today - timedelta(days=LOOKBACK_DAYS)

    pattern = os.path.join(OUTPUT_BASE, "**", "*.md")
    for filepath in glob.glob(pattern, recursive=True):
        filename = os.path.basename(filepath)
        if "AlphaXiv-Top10" not in filename:
            continue
        date_match = re.match(r'(\d{4})\.(\d{2})\.(\d{2})-AlphaXiv', filename)
        if not date_match:
            continue
        y, m, d = map(int, date_match.groups())
        file_date = datetime(y, m, d).date()
        if lookback_start <= file_date < today:
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    content = f.read()
                    ids = re.findall(r'\*\*ArXiv ID\*\*:\s*\[(\d+\.\d+)\]', content)
                    existing_ids.update(ids)
            except Exception:
                pass

    return existing_ids


def fetch_hf_daily_papers(date_str=None):
    """从 HuggingFace API 获取指定日期的 daily papers

    Args:
        date_str: 日期字符串 YYYY-MM-DD，默认为昨天（因为今天的可能还没更新完）

    Returns:
        list of dict: [{arxiv_id, title, abstract, upvotes, authors, url}, ...]
    """
    if date_str is None:
        # 先试今天，如果没有就用昨天
        today = datetime.now().strftime('%Y-%m-%d')
        yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
        dates_to_try = [today, yesterday]
    else:
        dates_to_try = [date_str]

    for date in dates_to_try:
        try:
            print(f"尝试获取 HuggingFace Daily Papers ({date})...")
            r = requests.get(f"{HF_API_URL}?date={date}", timeout=15)
            r.raise_for_status()
            data = r.json()

            if not data:
                print(f"  {date}: 无数据")
                continue

            papers = []
            for item in data:
                paper_info = item.get('paper', {})
                arxiv_id = paper_info.get('id', '')
                if not arxiv_id:
                    continue

                papers.append({
                    'arxiv_id': arxiv_id,
                    'title': paper_info.get('title', item.get('title', '')),
                    'abstract': paper_info.get('summary', item.get('summary', '')),
                    'upvotes': paper_info.get('upvotes', 0),
                    'url': f'https://arxiv.org/abs/{arxiv_id}',
                    'source': 'huggingface',
                    'hf_date': date,
                })

            # 按 upvotes 降序排列
            papers.sort(key=lambda x: x['upvotes'], reverse=True)
            print(f"  {date}: 获取到 {len(papers)} 篇论文")
            return papers, date

        except Exception as e:
            print(f"  {date}: 获取失败 - {e}")
            continue

    return [], None


def fetch_hf_multi_day(days=2):
    """获取最近N天的 HuggingFace Daily Papers，合并去重

    Returns:
        list of dict: 合并后的论文列表，按 upvotes 降序
    """
    all_papers = {}  # arxiv_id -> paper

    for i in range(days):
        date = (datetime.now() - timedelta(days=i)).strftime('%Y-%m-%d')
        papers, _ = fetch_hf_daily_papers(date)
        for p in papers:
            aid = p['arxiv_id']
            if aid not in all_papers or p['upvotes'] > all_papers[aid]['upvotes']:
                all_papers[aid] = p

    result = sorted(all_papers.values(), key=lambda x: x['upvotes'], reverse=True)
    print(f"最近{days}天合计: {len(result)} 篇去重论文")
    return result


def main():
    """独立运行：获取 HuggingFace Daily Papers 并显示"""
    print("=" * 50)
    print("HuggingFace Daily Papers Fetcher")
    print("=" * 50)

    existing_ids = get_existing_arxiv_ids()
    print(f"已有 {len(existing_ids)} 篇历史论文（30天内）")

    papers = fetch_hf_multi_day(days=2)

    new_papers = [p for p in papers if p['arxiv_id'] not in existing_ids]
    print(f"\n新论文（未在历史中出现）: {len(new_papers)} 篇")
    print("-" * 50)
    for i, p in enumerate(new_papers[:20], 1):
        print(f"{i}. [{p['arxiv_id']}] (↑{p['upvotes']}) {p['title'][:70]}")

    return new_papers


if __name__ == "__main__":
    main()
