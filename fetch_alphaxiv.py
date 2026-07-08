#!/usr/bin/env python3
"""
AlphaXiv Top 10 Daily Fetcher
自动获取alphaxiv每日热门论文并生成markdown笔记
环境: VPS (Linux)
"""

import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
import os
import sys
import re
import glob

# 配置
OBSIDIAN_VAULT = os.getenv("OBSIDIAN_VAULT", "/root/data/AGI-Frontier")
OUTPUT_BASE = f"{OBSIDIAN_VAULT}/FrontierPaper/alphaXiv解读"
ALPHAXIV_URL = "https://www.alphaxiv.org/"
LOOKBACK_DAYS = int(os.getenv("ALPHAXIV_LOOKBACK_DAYS", "30"))

def get_previous_week_arxiv_ids():
    """获取过去N天已提取的ArXiv ID，返回(所有ID集合, 昨天的ID集合)
    注意：严格排除今天的文件，确保同一天多次运行结果一致
    """
    all_existing_ids = set()
    yesterday_ids = set()

    try:
        # 查找过去30天的文件（递归搜索年/月子目录）
        pattern = os.path.join(OUTPUT_BASE, "**", "*.md")
        all_files = glob.glob(pattern, recursive=True)

        # 计算日期（使用 .date() 做纯日期比较，排除今天）
        today = datetime.now().date()
        lookback_start = today - timedelta(days=LOOKBACK_DAYS)
        yesterday = today - timedelta(days=1)

        for filepath in all_files:
            filename = os.path.basename(filepath)

            # 跳过非AlphaXiv文件
            if "AlphaXiv-Top10" not in filename:
                continue

            # 提取文件日期（格式: YYYY.MM.DD-AlphaXiv-Top10.md）
            date_match = re.match(r'(\d{4})\.(\d{2})\.(\d{2})-AlphaXiv', filename)
            if not date_match:
                continue

            year, month, day = map(int, date_match.groups())
            file_date = datetime(year, month, day).date()

            # 只处理 lookback 窗口内的文件，严格排除今天
            if lookback_start <= file_date < today:
                try:
                    with open(filepath, 'r', encoding='utf-8') as f:
                        content = f.read()
                        # 提取所有ArXiv ID
                        arxiv_ids = re.findall(r'\*\*ArXiv ID\*\*:\s*\[(\d+\.\d+)\]', content)
                        all_existing_ids.update(arxiv_ids)

                        # 如果是昨天的文件，单独记录
                        if file_date == yesterday:
                            yesterday_ids.update(arxiv_ids)
                except Exception as e:
                    print(f"警告: 读取文件失败 {filename}: {e}", file=sys.stderr)

        if all_existing_ids:
            print(f"过去{LOOKBACK_DAYS}天已提取 {len(all_existing_ids)} 篇论文，将进行去重")
        if yesterday_ids:
            print(f"昨天提取了 {len(yesterday_ids)} 篇论文")

        return all_existing_ids, yesterday_ids

    except Exception as e:
        print(f"警告: 获取历史记录失败: {e}", file=sys.stderr)
        return set(), set()

def fetch_top_papers(all_excluded_ids=None, yesterday_ids=None):
    """获取alphaxiv热门论文，返回(论文列表, 与昨日重合数量)
    使用 Playwright 模拟浏览器滚动，获取 30+ 篇论文（静态请求只能拿到 20 篇）。
    先尝试 Playwright，失败时 fallback 到 requests（仅 20 篇）。
    """
    if all_excluded_ids is None:
        all_excluded_ids = set()
    if yesterday_ids is None:
        yesterday_ids = set()

    try:
        all_titles = []
        all_abstracts = []
        all_arxiv = []

        # 方式1：Playwright 动态加载（30+ 篇）
        try:
            from playwright.sync_api import sync_playwright
            print("使用 Playwright 动态加载...")

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()

                max_retries = 3
                for attempt in range(max_retries):
                    try:
                        print(f"尝试连接 alphaxiv.org (第 {attempt + 1}/{max_retries} 次)...")
                        page.goto(ALPHAXIV_URL, timeout=30000)
                        print("连接成功!")
                        break
                    except Exception as e:
                        if attempt < max_retries - 1:
                            print(f"警告: 连接失败: {e}")
                            import time
                            time.sleep(5)
                        else:
                            raise

                # 等待页面渲染
                page.wait_for_timeout(5000)

                # 滚动多次触发懒加载，获取 100+ 篇（热门榜前40篇更新慢，需要更大范围）
                for scroll_i in range(5):
                    page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
                    page.wait_for_timeout(2000)

                # 从渲染后的 DOM 提取论文数据
                dom_papers = page.evaluate(r'''() => {
                    const cards = document.querySelectorAll('[class*="rounded-xl"][class*="border"]');
                    const results = [];
                    const seen = new Set();
                    cards.forEach(card => {
                        const link = card.querySelector('a[href*="/abs/"]');
                        if (!link) return;
                        const href = link.getAttribute('href') || '';
                        const match = href.match(/\/abs\/(\d+\.\d+)/);
                        if (!match || seen.has(match[1])) return;
                        seen.add(match[1]);
                        const title = link.textContent?.trim() || '';
                        // 尝试提取摘要文本
                        let abstract = '';
                        card.querySelectorAll('p, span, div').forEach(el => {
                            const text = el.textContent?.trim() || '';
                            if (text.length > 100 && text.length < 2000 && !text.includes(title)) {
                                if (!abstract || text.length > abstract.length) abstract = text;
                            }
                        });
                        results.push({ arxiv_id: match[1], title, abstract });
                    });
                    return results;
                }''')

                # 同时从页面源码提取原始 abstract（SSR 数据更完整）
                content = page.content()
                browser.close()

                # 从 SSR 数据补充 abstract
                abstract_map = {}
                idx = content.find('trendingPapers')
                if idx >= 0:
                    snippet = content[idx:idx+500000]
                    paper_pattern = r'title:"([^"]+)",abstract:"([^"]*?)".*?universal_paper_id:"(\d+\.\d+)"'
                    for title, abstract, arxiv_id in re.findall(paper_pattern, snippet):
                        if abstract:
                            abstract_map[arxiv_id] = abstract

                for dp in dom_papers:
                    aid = dp['arxiv_id']
                    all_arxiv.append(aid)
                    all_titles.append(dp['title'])
                    # 优先用 SSR 原始 abstract，fallback 到 DOM 提取的
                    all_abstracts.append(abstract_map.get(aid, dp['abstract']))

                print(f"Playwright 获取到 {len(all_arxiv)} 篇论文")

        except Exception as pw_err:
            print(f"Playwright 失败，fallback 到 requests: {pw_err}")

            # 方式2：fallback 到 requests（仅 20 篇）
            headers = {
                'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
            }
            max_retries = 3
            for attempt in range(max_retries):
                try:
                    print(f"尝试连接 alphaxiv.org (第 {attempt + 1}/{max_retries} 次)...")
                    response = requests.get(ALPHAXIV_URL, headers=headers, timeout=30, verify=True)
                    response.raise_for_status()
                    print("连接成功!")
                    break
                except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                    if attempt < max_retries - 1:
                        print(f"警告: 连接失败: {e}")
                        import time
                        time.sleep(5)
                    else:
                        raise

            idx = response.text.find('trendingPapers')
            if idx == -1:
                print("警告: 未找到trendingPapers数据", file=sys.stderr)
                return [], 0

            snippet = response.text[idx:idx+500000]
            paper_pattern = r'paper_group_id:"[^"]+",title:"([^"]+)",abstract:"([^"]*?)".*?universal_paper_id:"(\d+\.\d+)"'
            matched_papers = re.findall(paper_pattern, snippet)
            all_titles = [m[0] for m in matched_papers]
            all_abstracts = [m[1] for m in matched_papers]
            all_arxiv = [m[2] for m in matched_papers]
            print(f"requests fallback 获取到 {len(all_arxiv)} 篇论文")

        if not all_arxiv:
            print("警告: 未获取到任何论文数据", file=sys.stderr)
            return [], 0

        print(f"从alphaxiv获取到 {len(all_arxiv)} 篇论文")

        # 先统计Top10中与昨天重合的数量
        top10_ids = all_arxiv[:min(10, len(all_arxiv))]
        yesterday_overlap = len([arxiv_id for arxiv_id in top10_ids if arxiv_id in yesterday_ids])

        if yesterday_overlap > 0:
            print(f"今日Top10中有 {yesterday_overlap} 篇与昨日重合")

        # 构建论文列表，从榜单中顺延选择10篇不在过去7天列表中的论文
        papers = []

        for i in range(len(all_arxiv)):
            arxiv_id = all_arxiv[i]

            # 跳过过去N天已经有的论文
            if arxiv_id in all_excluded_ids:
                continue

            paper = {
                'title': all_titles[i],
                'arxiv_id': arxiv_id,
                'abstract': all_abstracts[i] if all_abstracts[i] else '摘要提取失败',
                'url': f'https://arxiv.org/abs/{arxiv_id}'
            }
            papers.append(paper)

            # 达到10篇新论文就停止
            if len(papers) >= 10:
                break

        if papers:
            print(f"成功提取 {len(papers)} 篇新论文 (顺延至第{i+1}名)")
        else:
            print(f"成功提取 0 篇新论文 (扫描了全部{len(all_arxiv)}篇)")

        if len(papers) == 0 and all_excluded_ids:
            print("警告: 榜单中所有论文在过去7天内都已提取过")

        return papers, yesterday_overlap

    except Exception as e:
        print(f"获取论文失败: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return None, 0

def categorize_paper(paper):
    """根据标题和摘要对论文进行分类"""
    title = paper.get('title', '').lower()
    abstract = paper.get('abstract', '').lower()
    text = title + ' ' + abstract

    categories = []

    # 架构创新关键词
    if any(kw in text for kw in ['architecture', 'model', 'transformer', 'attention', 'layer',
                                   'connection', 'mhc', 'manifold', 'structure', 'neural network',
                                   'nested', 'pairformer', 'embedding']):
        categories.append('架构创新')

    # Agent系统关键词
    if any(kw in text for kw in ['agent', 'agentic', 'tool', 'planning', 'reasoning',
                                   'action', 'environment', 'world model', 'robot', 'manipulation',
                                   'dexterous', 'vla', 'co-scientist']):
        categories.append('Agent系统')

    # 长上下文关键词
    if any(kw in text for kw in ['long context', 'context window', 'memory', 'recursive',
                                   'compression', 'video', 'long-horizon', 'continual learning']):
        categories.append('长上下文')

    # 训练方法关键词
    if any(kw in text for kw in ['training', 'fine-tuning', 'rlvr', 'reinforcement learning',
                                   'peft', 'lora', 'pretraining', 'optimization', 'reward',
                                   'test-time training', 'meta-learning']):
        categories.append('训练方法')

    # 推理与生成关键词
    if any(kw in text for kw in ['reasoning', 'thinking', 'inference', 'generation', 'diffusion',
                                   'multimodal', 'visual', 'language model']):
        if '推理与生成' not in categories:
            categories.append('推理与生成')

    # 如果没有匹配任何分类，归为其他
    if not categories:
        categories.append('其他')

    return categories

def extract_key_terms(title):
    """从标题提取关键技术术语"""
    # 常见技术术语映射（英文 -> 中文）
    term_mapping = {
        'transformer': '变换器 (Transformer)',
        'attention': '注意力机制 (Attention)',
        'diffusion': '扩散模型 (Diffusion)',
        'agent': '智能体 (Agent)',
        'reinforcement learning': '强化学习 (Reinforcement Learning)',
        'world model': '世界模型 (World Model)',
        'reasoning': '推理 (Reasoning)',
        'multimodal': '多模态 (Multimodal)',
        'embedding': '嵌入 (Embedding)',
        'test-time training': '测试时训练 (Test-Time Training)',
        'language model': '语言模型 (Language Model)',
        'neural network': '神经网络 (Neural Network)',
        'fine-tuning': '微调 (Fine-Tuning)',
        'architecture': '架构 (Architecture)',
        'optimization': '优化 (Optimization)',
        'nested learning': '嵌套学习 (Nested Learning)',
        'recursive': '递归 (Recursive)',
        'planning': '规划 (Planning)',
        'generation': '生成 (Generation)',
        'compression': '压缩 (Compression)',
        'long context': '长上下文 (Long Context)',
    }

    # 提取关键词
    title_lower = title.lower()
    found_terms = []

    for eng_term, cn_term in term_mapping.items():
        if eng_term in title_lower:
            found_terms.append(cn_term)

    return found_terms

def interpret_paper(paper):
    """生成论文基础信息（为后续深度分析做准备）"""
    title = paper.get('title', '')
    abstract = paper.get('abstract', '')

    # 提取关键术语
    key_terms = extract_key_terms(title)

    # 从摘要提取前150字作为简要介绍
    brief_intro = abstract[:200] + '...' if len(abstract) > 200 else abstract

    return {
        'key_terms': key_terms,
        'brief_intro': brief_intro,
    }

def generate_markdown(papers, date_str, yesterday_overlap_count=0):
    """生成markdown内容"""

    # 对论文进行分类统计
    topic_counts = {
        '架构创新': 0,
        'Agent系统': 0,
        '长上下文': 0,
        '训练方法': 0,
        '推理与生成': 0,
        '其他': 0
    }

    paper_topics = []
    for paper in papers:
        topics = categorize_paper(paper)
        paper_topics.append(topics)
        for topic in topics:
            if topic in topic_counts:
                topic_counts[topic] += 1

    # Front Matter
    content = f"""# AlphaXiv Top 10 热门论文 | {date_str}

> **数据来源**: [alphaXiv.org](https://www.alphaxiv.org/)
> **整理日期**: {datetime.now().strftime('%Y年%m月%d日')}
> **论文数量**: {len(papers)}篇
> **自动生成**: 基础框架
> **与昨日重合**: {yesterday_overlap_count}篇

> **使用说明**:
> - 本文件由脚本自动生成,包含论文基本信息和分类
> - 深度解读由定时任务自动调用 Codex CLI 完成
> - 深度解读会补充: 核心贡献、技术亮点、实践价值、对比分析等

---

## 今日热点主题分布

```
主题分类:
├── 架构创新: {topic_counts['架构创新']}篇
├── Agent系统: {topic_counts['Agent系统']}篇
├── 长上下文: {topic_counts['长上下文']}篇
├── 训练方法: {topic_counts['训练方法']}篇
├── 推理与生成: {topic_counts['推理与生成']}篇
└── 其他: {topic_counts['其他']}篇

与昨日重合论文: {yesterday_overlap_count}篇
```

**注**: 一篇论文可能属于多个主题

---

## 论文目录

"""

    # 添加可点击的目录
    for i, paper in enumerate(papers, 1):
        title = paper.get('title', 'Unknown Title')
        # 创建锚点链接（移除特殊字符）
        anchor = title.lower().replace(' ', '-').replace(':', '').replace(',', '').replace('(', '').replace(')', '').replace('.', '')
        content += f"{i}. [{title}](#{anchor})\n"

    content += "\n---\n\n"

    # 论文列表
    for i, paper in enumerate(papers, 1):
        topics = paper_topics[i-1]
        topic_tags = ' | '.join(topics)
        interpretation = interpret_paper(paper)

        # 构建关键术语展示
        key_terms_str = ''
        if interpretation['key_terms']:
            key_terms_str = ' | '.join(interpretation['key_terms'])

        source_label = paper.get('source', 'alphaxiv')
        upvotes = paper.get('upvotes', '')
        source_str = f"**来源**: {source_label}"
        if upvotes:
            source_str += f" (↑{upvotes})"

        content += f"""## {i}. {paper.get('title', 'Unknown Title')}

**ArXiv ID**: [{paper.get('arxiv_id', 'N/A')}]({paper.get('url', '#')})
{source_str}
**主题**: {topic_tags}
{f'**关键技术**: {key_terms_str}' if key_terms_str else ''}

### 简要介绍

{interpretation['brief_intro']}

### 深度解读

> **待补充**: 本节需要 Codex 深度分析

**建议分析维度**:
- 核心贡献 / 技术亮点
- 创新方法与技术原理
- 实验结果与性能对比
- 实践价值与应用场景
- 与已有工作的关联

[查看原文]({paper.get('url', '#')})

---

"""

    # 综合洞察
    content += """## 综合洞察

> **待补充**: 趋势分析需要 Codex 深度理解后补充

**建议分析方向**:
- 今日主题分布与技术趋势
- 与近期热点的关联性
- 潜在的研究方向与应用价值
- 值得重点关注的论文推荐

---

**标签**: #AlphaXiv #HuggingFace #Top10 #自动同步

**数据源**: alphaXiv + HuggingFace Daily Papers
**自动抓取时间**: """ + datetime.now().strftime('%Y-%m-%d %H:%M:%S') + """
**下次自动更新**: 明日22:00
**深度解读**: 需手动触发

---

## Sources:
- [alphaXiv - Explore](https://www.alphaxiv.org/)
- [HuggingFace Daily Papers](https://huggingface.co/papers)
"""

    return content

def save_to_obsidian(content, date_str):
    """保存到输出目录（按年/月子目录组织）
    如果今天的文件已存在，以本次输出覆盖（22:00 cron 为最终版本）
    """
    filename = f"{date_str}-AlphaXiv-Top10.md"
    # 从date_str (YYYY.MM.DD) 提取年月用于子目录
    parts = date_str.split('.')
    year, month = parts[0], parts[1]
    output_dir = os.path.join(OUTPUT_BASE, year, month)
    filepath = os.path.join(output_dir, filename)

    try:
        # 确保年/月目录存在
        os.makedirs(output_dir, exist_ok=True)

        # 检测已有文件
        if os.path.exists(filepath):
            old_size = os.path.getsize(filepath)
            print(f"检测到已有文件 ({old_size} bytes)，将以最新抓取结果覆盖")

        # 写入文件
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(content)

        new_size = os.path.getsize(filepath)
        print(f"成功保存到: {filepath} ({new_size} bytes)")
        return filepath
    except Exception as e:
        print(f"保存失败: {e}", file=sys.stderr)
        return None

def main():
    """主函数：合并 alphaxiv + HuggingFace Daily Papers 双数据源"""
    print("开始获取论文（alphaxiv + HuggingFace Daily Papers）...")

    # 获取当前日期
    date_str = datetime.now().strftime('%Y.%m.%d')

    # 检查今天的文件是否已存在
    parts = date_str.split('.')
    today_file = os.path.join(OUTPUT_BASE, parts[0], parts[1], f"{date_str}-AlphaXiv-Top10.md")
    if os.path.exists(today_file):
        mtime = datetime.fromtimestamp(os.path.getmtime(today_file))
        print(f"今日文件已存在 (创建于 {mtime.strftime('%H:%M:%S')})，将重新抓取并覆盖")

    # 获取过去N天已提取的论文ID（严格排除今天，确保幂等）
    print("检查历史记录（排除今天）...")
    all_excluded_ids, yesterday_ids = get_previous_week_arxiv_ids()

    # ========== 数据源1: alphaxiv ==========
    print("\n[数据源1] 正在连接alphaxiv...")
    alphaxiv_papers, yesterday_overlap = fetch_top_papers(
        all_excluded_ids=all_excluded_ids, yesterday_ids=yesterday_ids
    )
    if alphaxiv_papers is None:
        alphaxiv_papers = []
    print(f"alphaxiv: {len(alphaxiv_papers)} 篇新论文")

    # ========== 数据源2: HuggingFace Daily Papers ==========
    print("\n[数据源2] 正在获取 HuggingFace Daily Papers...")
    try:
        from fetch_hf_papers import fetch_hf_multi_day
        hf_papers = fetch_hf_multi_day(days=2)
    except Exception as e:
        print(f"HuggingFace 获取失败: {e}")
        hf_papers = []

    # 过滤掉已有的
    hf_new = [p for p in hf_papers if p['arxiv_id'] not in all_excluded_ids]
    print(f"HuggingFace: {len(hf_new)} 篇新论文（去重后）")

    # ========== 合并去重 ==========
    print("\n[合并] 合并双数据源...")
    merged = {}

    # 先加 HuggingFace 高热度论文（upvotes >= 10，这些是真正的当日热点）
    hf_hot = [p for p in hf_new if p.get('upvotes', 0) >= 10]
    for p in hf_hot:
        aid = p['arxiv_id']
        if aid not in merged:
            merged[aid] = p

    # 再加 alphaxiv 的（补充 HF 没覆盖的）
    for i, p in enumerate(alphaxiv_papers):
        aid = p['arxiv_id']
        if aid not in merged:
            p['source'] = 'alphaxiv'
            p['rank'] = i + 1
            merged[aid] = p
        elif 'upvotes' not in merged[aid]:
            merged[aid]['upvotes'] = 0

    # 再补充 HF 低热度的（upvotes < 10，填满名额）
    hf_rest = [p for p in hf_new if p.get('upvotes', 0) < 10]
    for p in hf_rest:
        aid = p['arxiv_id']
        if aid not in merged:
            merged[aid] = p

    papers = list(merged.values())

    # 限制总数为 10 篇
    if len(papers) > 10:
        papers = papers[:10]

    print(f"合并结果: {len(papers)} 篇论文")
    for p in papers:
        src = p.get('source', 'unknown')
        upvotes = p.get('upvotes', '')
        upvote_str = f" ↑{upvotes}" if upvotes else ""
        print(f"  [{p['arxiv_id']}] ({src}{upvote_str}) {p['title'][:50]}")

    if len(papers) == 0:
        print("未获取到新论文（两个数据源都没有新内容）")
        print("建议：手动触发 Codex 深度分析")
        sys.exit(1)

    print(f"\n最终统计: 获取{len(papers)}篇新论文, 与昨日重合{yesterday_overlap}篇")

    # 生成markdown
    print("生成markdown笔记...")
    content = generate_markdown(papers, date_str, yesterday_overlap_count=yesterday_overlap)

    # 保存
    print("保存文件...")
    filepath = save_to_obsidian(content, date_str)

    if filepath:
        today_short = datetime.now().strftime('%-m.%d')
        print(f"\n完成！")
        print(f"文件位置: {filepath}")
        print(f"\n下一步: 进入 Codex CLI 执行深度解读:")
        print(f"   codex exec --cd {OBSIDIAN_VAULT} '按照 .claude/commands/alphaxiv-deep-read.md 解读 {today_short}'")
    else:
        sys.exit(1)

if __name__ == "__main__":
    main()
