# ORX - OpenReview eXtractor

> 论文评审数据批量提取工具

从 OpenReview API 批量获取论文、评审、讨论数据，支持多格式结构化存储与可视化（本项目以 ICLR 2026 为例子）。

## 功能特性

- 📥 **批量提取** - 自动分页获取全部投稿，批量抓取评审数据
- 💾 **多格式存储** - SQLite 数据库 / CSV 表格 / JSON 文件
- 🔗 **讨论线程关联** - 自动将评论关联到对应 Reviewer
- 📊 **可视化查看** - HTML 页面展示论文和评审详情
- 🔒 **隐私安全** - 双盲评审期间不含作者敏感信息

## 快速开始

> Python 3.10+，仅使用标准库，无需额外安装

### 1. 获取论文 ID 列表

```bash
python fetch_forum_ids.py forum_ids.txt
```

### 2. 批量提取数据

```bash
# 完整提取（约 1.5-2 小时）
python batch_extractor.py forum_ids.txt ./data

# 提取前 1000 篇测试
head -1000 forum_ids.txt > ids_1000.txt
python batch_extractor.py ids_1000.txt ./data
```

### 3. 单篇提取

```bash
# 使用 forum ID
python openreview_extractor.py FPLNSx1jmL ./output

# 使用完整 URL
python openreview_extractor.py "https://api2.openreview.net/notes?...&forum=xxx" output.json
```

### 4. 可视化查看

```bash
python -m http.server 8080
# 浏览器打开 http://localhost:8080/viewer.html
```

## 输出文件

| 文件                        | 说明                                 |
| --------------------------- | ------------------------------------ |
| `openreview.db`             | SQLite 数据库（完整数据）            |
| `openreview_full.csv`       | CSV 表格（论文信息 + Review 评分列） |
| `openreview_top1000.csv`    | CSV 表格（前 1000 条）               |
| `temp_csv/openreview_*.csv` | 抓取过程中的断点快照                 |
| `failed_ids.txt`            | 失败的 ID 列表                       |

## 数据结构

### SQLite 表

| 表          | 说明                                 |
| ----------- | ------------------------------------ |
| `papers`    | 论文基本信息（标题、摘要、关键词等） |
| `reviews`   | 评审详情（评分、优缺点、问题等）     |
| `comments`  | 评论和讨论                           |
| `meta_info` | 统计信息（平均分、评审数等）         |

### CSV 列

```
论文: forum_id, title, abstract, keywords, primary_area, pdf_url, ...
统计: num_reviews, avg_rating, min_rating, max_rating, avg_confidence
Review 1-6: review{N}_reviewer_id, review{N}_rating, review{N}_soundness,
            review{N}_presentation, review{N}_contribution, review{N}_summary,
            review{N}_strengths, review{N}_weaknesses, review{N}_questions
```

### JSON 结构

```json
{
  "paper": { "forum", "title", "abstract", "keywords", "pdf_url", ... },
  "reviews": [{ "reviewer_id", "rating", "soundness", "strengths", ... }],
  "comments": [{ "author_id", "content", "reply_to_reviewer", "part_info", ... }],
  "discussion_threads": [{ "reviewer_id", "comments": [...] }],
  "general_comments": [...],
  "meta_info": { "avg_rating", "num_reviews", ... }
}
```

## 文件说明

| 文件                      | 功能                            |
| ------------------------- | ------------------------------- |
| `fetch_forum_ids.py`      | 分页获取 ICLR 2026 投稿 ID 列表 |
| `openreview_extractor.py` | 核心提取器，单篇/批量导出 JSON  |
| `batch_extractor.py`      | 批量抓取 + SQLite/CSV 存储      |
| `viewer.html`             | 本地 JSON 可视化查看器          |

## 隐私说明

提取的数据**不含敏感信息**：

- ✅ `authors` - 双盲评审期间为空数组
- ✅ `reviewer_id` - 匿名标识（如 `Reviewer_76SK`）
- ✅ `author_id` - 显示为 `Authors` 或匿名 ID

## 注意事项

- 请对 OpenReview API 保持友好访问，脚本内置 `delay` 限流
- OpenReview 字段命名可能随会议配置变化，如抓取异常需调整 `domain/venueid` 等参数

## License

MIT
