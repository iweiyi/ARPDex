from dataclasses import dataclass

from .config import LanguageCode


JSON_ONLY: dict[LanguageCode, str] = {
    "en": "Return exactly one valid JSON object.",
    "zh-CN": "仅输出一个有效的 JSON 对象 (JSON object)。",
    "zh-TW": "只輸出一個有效的 JSON 物件。",
    "ja": "有効な JSON オブジェクトを 1 つだけ出力してください。",
}

ABSTRACT_ONLY: dict[LanguageCode, str] = {
    "en": "No PDF is attached. Base your answer only on the title and abstract and state the limits of that evidence.",
    "zh-CN": "本次未附上 PDF，请仅依据标题和摘要作答并说明证据限制。",
    "zh-TW": "本次未附上 PDF，請僅依據標題與摘要作答，並說明證據的限制。",
    "ja": "PDF は添付されていません。タイトルと要旨だけを根拠とし、その制約を明記してください。",
}


@dataclass(frozen=True)
class NoteCopy:
    headings: tuple[str, str, str, str, str, str]
    abstract: str
    placeholder: str


NOTE_COPY: dict[LanguageCode, NoteCopy] = {
    "en": NoteCopy(
        ("Key Finding in One Sentence", "Research Question", "Core Method", "Key Experiments and Results",
         "Limitations and Implications", "Related Topics"),
        "Original Abstract", "To be completed",
    ),
    "zh-CN": NoteCopy(
        ("一句话核心结论", "研究问题", "核心方法", "关键实验与数据", "局限性与启发", "相关主题双链"),
        "英文摘要", "待补充",
    ),
    "zh-TW": NoteCopy(
        ("一句話核心結論", "研究問題", "核心方法", "關鍵實驗與數據", "限制與啟發", "相關主題雙向連結"),
        "原文摘要", "待補充",
    ),
    "ja": NoteCopy(
        ("一文でわかる結論", "研究課題", "主要な手法", "主な実験と結果", "限界と示唆", "関連トピック"),
        "原文の要旨", "未記入",
    ),
}


@dataclass(frozen=True)
class ReportCopy:
    headings: tuple[str, str, str, str, str, str]
    metadata_line: str
    weekly_tag: str
    monthly_tag: str
    unnamed_topic: str
    no_topics: str
    no_keywords: str
    unnamed_paper: str
    default_reason: str
    no_papers: str
    topic_column: str
    count_column: str
    keyword_label: str
    keyword_separator: str
    list_separator: str


REPORT_COPY: dict[LanguageCode, ReportCopy] = {
    "en": ReportCopy(
        headings=("Executive Summary", "Research Trends", "Keyword Trends", "Featured Papers",
                  "Outlook and Next Steps", "Period Summary"),
        metadata_line="Period {start} to {end} | Papers included {count} | Generated {generated}",
        weekly_tag="Weekly Research Trends", monthly_tag="Monthly Research Trends",
        unnamed_topic="Unnamed Topic", no_topics="No topic trends are available.",
        no_keywords="No keyword trends are available.", unnamed_paper="Untitled Paper",
        default_reason="Recommended for closer reading.", no_papers="No featured papers are available.",
        topic_column="Research Topic", count_column="Papers", keyword_label="Top 10 Tags",
        keyword_separator=", ", list_separator=": ",
    ),
    "zh-CN": ReportCopy(
        headings=("核心洞察", "领域动态", "高频关键词与技术演进", "重点推荐论文", "后续跟踪建议", "周期统计摘要"),
        metadata_line="统计周期：{start} 至 {end} ｜ 纳入论文：{count} 篇 ｜ 生成时间：{generated}",
        weekly_tag="趋势周报", monthly_tag="趋势月报",
        unnamed_topic="未命名领域", no_topics="暂无细分领域动态。", no_keywords="暂无关键词演进分析。",
        unnamed_paper="未命名论文", default_reason="值得重点精读。", no_papers="暂无重点推荐论文。",
        topic_column="研究方向", count_column="论文数", keyword_label="高频标签 Top 10",
        keyword_separator="、", list_separator="：",
    ),
    "zh-TW": ReportCopy(
        headings=("核心洞察", "領域動態", "高頻關鍵詞與技術演進", "重點推薦論文", "後續追蹤建議", "期間統計摘要"),
        metadata_line="統計期間：{start} 至 {end} ｜ 納入論文：{count} 篇 ｜ 產生時間：{generated}",
        weekly_tag="趨勢週報", monthly_tag="趨勢月報",
        unnamed_topic="未命名領域", no_topics="目前沒有細分領域動態。", no_keywords="目前沒有關鍵詞趨勢分析。",
        unnamed_paper="未命名論文", default_reason="值得仔細閱讀。", no_papers="目前沒有推薦論文。",
        topic_column="研究領域", count_column="論文數", keyword_label="前 10 個高頻標籤",
        keyword_separator="、", list_separator="：",
    ),
    "ja": ReportCopy(
        headings=("要約", "分野別の動向", "頻出キーワードと技術の動向", "注目論文", "今後の展望と調査方針", "期間内の集計"),
        metadata_line="集計期間：{start} 〜 {end} ｜ 対象論文：{count} 件 ｜ 作成日時：{generated}",
        weekly_tag="研究動向週報", monthly_tag="研究動向月報",
        unnamed_topic="名称未設定の分野", no_topics="分野別の動向データはありません。",
        no_keywords="キーワードの動向データはありません。", unnamed_paper="タイトル未設定の論文",
        default_reason="精読を推奨します。", no_papers="注目論文はありません。",
        topic_column="研究分野", count_column="論文数", keyword_label="頻出タグ上位 10 件",
        keyword_separator="、", list_separator="：",
    ),
}
