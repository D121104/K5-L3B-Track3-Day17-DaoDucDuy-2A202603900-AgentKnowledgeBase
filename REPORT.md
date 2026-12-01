# Báo cáo Lab Day 17 — Agent Knowledge Base

> Tối đa 4 trang. Mỗi nhận định nên dẫn về một con số hoặc một câu hỏi cụ thể (`q11`, `q14`…).

**Họ tên:** Đào Đức Duy · **MSSV:** 2A202603900 · **Provider / model:** `LLM_PROVIDER=codex-cli`, `MODEL_STRONG=gpt-6-sol`, `MODEL_FAST=gpt-6-luna`

## 0. Đọc repo (mục 0.1)

1. Các hệ thống dùng chung `llm.chat()` để gọi model theo tier và cách tính token/chi phí; khác biệt chính là cách truy xuất và ngữ cảnh đưa vào. Trong `llm.imap()`, token usage của worker được gộp vào bộ đếm của thread gọi thông qua `_merge()`.
2. Mỗi trang có `url`, `title`, `section`, `prev`, `next`, `links`, `symbols` và `markdown`; `load_pages()` bổ sung `slug`. `prev`/`next` và `links` hỗ trợ điều hướng, theo liên kết; `symbols` là các API mention xác định, được dùng để dựng thực thể/cạnh trong knowledge graph.
3. Các loại câu hỏi gồm `single_hop` (13), `multi_hop` (4), `aggregation` (2), `cross_component` (3), `conflict` (1) và `unanswerable` (2). Tôi dự đoán flat RAG dễ gặp khó hơn với `multi_hop`, `cross_component`, `aggregation` và `conflict`, vì các loại này cần ghép thông tin từ nhiều phần/trang hoặc nhận ra mâu thuẫn; sẽ đối chiếu dự đoán này với kết quả benchmark ở mục 7.

## 1. Khám phá corpus

| Section        | Số trang |
| -------------- | -------- |
| about          | 5        |
| basics         | 8        |
| best-practices | 7        |
| examples       | 13       |
| features       | 12       |
| graph-nexus    | 3        |
| installing     | 10       |
| integrations   | 6        |
| site           | 1        |
| timeline-js    | 24       |
| timeline-react | 21       |
| **Tổng**       | **110**  |

Trang dài nhất: `graph-nexus-timeline-js-api` (41.246 ký tự); ngắn nhất: `examples-teammessages` (105 ký tự). Số cặp gần trùng: 16 (Jaccard shingle 5 từ >= 0,5, chỉ so sánh khác section). Top symbol: `Chart.load` (12 trang), `Chart.layout` (10), `Chart.foreground` (8).

Các section `timeline-js` và `timeline-react` có tổng cộng 45 trang; phép đo trên tìm thấy 16 cặp gần trùng giữa hai section, trong đó hai trang `handling-time` đạt Jaccard 0,978. Nội dung tương tự có thể khiến chunk retrieval trả về phiên bản JS và React cùng lúc, trong khi tài liệu API rất dài (trang dài nhất 41.246 ký tự) làm thông tin liên quan dễ bị chia ra nhiều chunk. Ngoài trùng lặp và phân tán, q11 còn yêu cầu phát hiện mâu thuẫn giữa nhiều trang về phụ thuộc PDF, nên chỉ lấy được một chunk khớp từ khóa có thể không đủ để trả lời chính xác.

## 2. Chunking, BM25, flat RAG

| Câu hỏi                     | Gold page                                                                                                         | `fixed` top-6 có gold? | `heading` top-6 có gold? |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------- | ---------------------- | ------------------------ |
| q01 WebGL support           | `graph-nexus-integrations-webgl`                                                                                  | 1/1                    | 1/1                      |
| q03 default layout          | `graph-nexus-basics-layout-basics`                                                                                | 1/1                    | 1/1                      |
| q07 centrality direction    | `graph-nexus-features-graph-centrality`                                                                           | 1/1                    | 1/1                      |
| q10 3D + map mode           | `graph-nexus-features-3d-view`; `graph-nexus-basics-map-mode`                                                     | 1/2                    | 1/2                      |
| q11 PDF dependency conflict | `graph-nexus-features-pdf-export`; `graph-nexus-about-security`; `graph-nexus-integrations-third-party-libraries` | 2/3                    | 3/3                      |

Đo trên 23 câu có gold page (top-6 chunk, BM25, không bật embedding), cả `fixed` và `heading` đều lấy được ít nhất một gold page ở 23/23 câu. Tuy nhiên, mức bao phủ toàn bộ gold khác nhau ở ví dụ đa trang: q10 chỉ lấy được trang 3D, thiếu trang map mode ở cả hai chiến lược; q11 lấy 2/3 trang với `fixed` và 3/3 với `heading`. Breadcrumb đưa tiêu đề và đường dẫn heading vào văn bản được lập chỉ mục, giúp BM25 khớp từ khóa chủ đề khi chunk chỉ chứa phần thân; tokenizer tách camelCase/dotted API thành cả tên gốc và thành phần, nên truy vấn có thể khớp cách viết API hoặc từ riêng lẻ.

## 3. Agentic loop

| Câu                                   | Số bước | Chuỗi hành động                                                                                                                | Dừng vì                                                 |
| ------------------------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------- |
| q01                                   | 1       | `answer`                                                                                                                       | Judge đánh giá evidence đủ ngay lượt đầu                |
| Thử follow links: deprecation process | 4       | `follow_links(graph-nexus-about-deprecation-process)` → `search` × 3                                                           | Đạt `max_steps=4`; vẫn thiếu ngữ cảnh                   |
| q24                                   | 2       | `search(commercial Nexus license cost per developer seat)` → `search(Graph Nexus commercial license per developer seat price)` | Lượt tìm thứ hai không thêm evidence; generator abstain |

Các lần chạy dùng Codex CLI với `gpt-6-luna` (fast) và `gpt-6-sol` (strong). Ở q01, agentic dùng 2 lời gọi, 1.066 token vào / 47 ra và 11,18 giây; flat dùng 1 lời gọi, 632 vào / 35 ra và 6,55 giây. Chi phí ước tính: agentic $0,001258, flat $0,001614.

## 4. Compiled wiki

- Dòng `CONFLICT:` từ `data/wiki/_lint.md`: `- **export**: CONFLICT: PDF export has no extra dependencies because its writer is built into Nexus. [graph-nexus-features-pdf-export] vs PDF export uses PDFKit and can also use SVG-to-PDFKit. [graph-nexus-integrations-third-party-libraries]`. Trang gốc `graph-nexus-features-pdf-export` mục Dependencies nói không cần cài thêm; `graph-nexus-integrations-third-party-libraries` mục Runtime dependencies nói PDF export dùng PDFKit và tùy chọn SVG-to-PDFKit. Đây là mâu thuẫn thực trong corpus.
- Build đủ 110 trang, 22 topic; phát hiện 16 trang near-duplicate và 21 dòng conflict. `out/index_costs.json`: 132 lời gọi (110 ghi chú trang + 22 biên dịch topic), 216.676 token vào / 46.035 token ra, 1.488,2 giây LLM, chi phí ước tính $0,3171.

## 5. Knowledge graph

| Loại node / quan hệ                                                                                                                               | Số lượng                                           | Lớp                 |
| ------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------- | ------------------- |
| Page / Section / Symbol / Object                                                                                                                  | 110 / 11 / 266 / 11                                | deterministic nodes |
| Entity: Feature / Method / Option / Event / Library / Mode / Component / Value                                                                    | 195 / 36 / 106 / 18 / 31 / 20 / 40 / 87 (tổng 533) | LLM nodes           |
| IN_SECTION / NEXT / LINKS_TO / MENTIONS / MEMBER_OF                                                                                               | 110 / 95 / 347 / 434 / 256 (tổng 1.242)            | deterministic edges |
| Triple relations (CONFIGURED_BY 213; REQUIRES 141; DEFAULT_IS 89; PART_OF 77; IGNORES 26; ALTERNATIVE_TO 21; INCOMPATIBLE_WITH 10; REPLACED_BY 9) | 586                                                | LLM edges           |
| MENTIONED_IN / RELATED                                                                                                                            | 893 / 456 (tổng 1.349)                             | derived edges       |

- Tổng graph: 931 node, 3.177 edge. Trong 586 triple đầu ra, bị loại do sai ontology 0/586 (0%) và sai evidence 0/586 (0%).
- 3 triple hữu ích: `chart.load REQUIRES GraphNexus.create` (trang `graph-nexus-basics-loading-data`); `map mode REQUIRES Leaflet` (`graph-nexus-integrations-third-party-libraries`); `chart.expand ALTERNATIVE_TO chart.load` (`graph-nexus-basics-loading-data`).
- Triple sai ngữ nghĩa lọt qua: `Component Graph ALTERNATIVE_TO Method GraphNexus.getGraphEngine`, evidence “Graph analysis, from `chart.graph()` or `GraphNexus.getGraphEngine()`.” Trang nêu `chart.graph()` là method thay thế, nhưng triple dùng `Graph` làm head; kiểm tra chỉ xác nhận trích dẫn xuất hiện trong trang và relation/type thuộc ontology, không kiểm tra entity có đúng với ý nghĩa trích dẫn.
- Build graph: 110 lời gọi, 148.195 token vào / 34.548 token ra; chi phí ước tính $0,6419. Stretch `SIMILAR_TO` cho 168 cặp khi tính thử trên graph; các cạnh này chưa lưu vào graph mặc định.

## 6. GraphRAG

- q11: subgraph có 154 node / 287 cạnh và chạm 50 trang, trong đó có đủ ba gold page `graph-nexus-features-pdf-export`, `graph-nexus-about-security`, `graph-nexus-integrations-third-party-libraries`. Flat top-6 là `graph-nexus-about-security`, `graph-nexus-integrations-third-party-libraries`, `graph-nexus-basics-architecture`, `graph-nexus`, `graph-nexus-features-chart-export`, `graph-nexus-features-pdf-export` (cả ba gold đều có). GraphRAG chỉ đưa 6 passage vào context: chart-export, rollup, graph-nexus, PDF-export, architecture, map-mode; hai nguồn security/third-party vẫn xuất hiện trong các fact có trích nguồn.
- Tắt hub cut-off làm subgraph tăng từ 154 node / 287 cạnh lên 261 node / 549 cạnh. Câu trả lời không đổi: “Yes. PDF export requires PDFKit; SVG-to-PDFKit is optional.” Cả hai lần đều không nêu rõ mâu thuẫn với trang PDF export nói writer tích hợp sẵn; mở rộng thêm graph không cải thiện câu trả lời trong ca này.

## 7. Benchmark

Dán bảng chính từ `out/benchmark.md`:

| system      | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
| ----------- | -------- | ---------------- | ----------- | --------- | --------------- | -------------- | ------ |
| closed_book | 30%      | 0%               | 7.50        | 1.0       | 67 / 43         | 0.0006         | 0      |
| flat        | 86%      | 93%              | 6.72        | 1.0       | 1134 / 48       | 0.0028         | 0      |
| agentic     | 92%      | 92%              | 14.93       | 2.4       | 2377 / 86       | 0.0024         | 0      |
| wiki        | 72%      | 98%              | 6.58        | 1.0       | 1362 / 45       | 0.0032         | 0      |
| graph       | 74%      | 78%              | 6.41        | 1.0       | 2607 / 42       | 0.0056         | 0      |
| hybrid      | 82%      | 98%              | 6.26        | 1.0       | 2777 / 45       | 0.0060         | 0      |

1. Agentic cao nhất ở single-hop (96%, n=13) và aggregation (100%, n=2); ví dụ q13 đạt 1.0 trong khi flat đạt 0.5. Wiki thắng conflict (q11, 1.0) vì nêu cả hai tuyên bố PDF trái nhau; cross-component hoà giữa flat/agentic/wiki (83%), còn multi-hop hoà flat/agentic/wiki/hybrid (88%). Các nhóm conflict và aggregation có cỡ mẫu rất nhỏ.
2. Recall cao không đảm bảo câu trả lời đúng: wiki có recall 100% ở q03 nhưng được judge 0 vì trả lời abstain dù tài liệu nêu default layout. Graph đạt recall 100% ở q17 nhưng vẫn 0 vì cũng abstain, bỏ sót câu trả lời có trong evidence. Ngược lại q11 cho thấy lấy đủ trang chưa đủ để thắng: flat recall 100% nhưng score 0.5 vì không nêu mâu thuẫn, còn wiki cũng recall 100% và score 1.0.
3. Không có điểm hoà vốn so với flat theo chi phí suy luận đo được: wiki tốn $0,003171/câu so với flat $0,002750 (chênh +$0,000421); graph tốn $0,005636/câu (+$0,002886). Cộng thêm chi phí index lần lượt $0,3171 và $0,6419 làm tổng chi phí tăng thêm theo số câu, không thể được bù khi inference/query cũng đắt hơn flat.
4. Kiểm tra tay 5 mẫu q01/flat, q03/wiki, q11/wiki, q17/graph, q24/closed_book: đồng ý với judge **5/5**. Đây là mẫu nhỏ có chủ đích gồm câu đúng, sai, conflict và abstain, không phải đánh giá độc lập; judge cùng model generator có thể ưu tiên cách diễn đạt/độ dài của chính model và tự xác nhận câu trả lời nghe hợp lý.

Bootstrap ghép cặp 1.000 lần trên 25 câu: chênh agentic − flat là +6 điểm %, CI 95% [0, +14]; wiki − flat −14 điểm %, CI [−30, 0]; graph − flat −12 điểm %, CI [−22, −2]; hybrid − flat −4 điểm %, CI [−12, +4]. Chỉ khoảng của graph không chứa 0 trong phép lấy mẫu này, nhưng chênh lệch vẫn cần kiểm tra thêm trên tập câu lớn hơn. Giới hạn: 25 câu, một lần chạy và judge dùng cùng model family với generator; giá `$` là ước lượng từ `PRICE_*` trong `.env`.

## 8. Khuyến nghị

> _"Với một bộ tài liệu SDK thật của công ty, tôi sẽ chọn flat làm mặc định vì đạt 86% với chi phí và độ trễ thấp; chỉ bật agentic cho câu hỏi khó cần thêm evidence."_

Agentic đạt 92% nhưng trung bình mất 14,93 giây và 2,4 lời gọi mỗi câu; đây là đánh đổi đáng cân nhắc khi độ chính xác quan trọng hơn độ trễ. Tôi sẽ giữ wiki cho tình huống cần tổng hợp mâu thuẫn, như q11, thay vì dùng nó cho mọi câu vì accuracy chung là 72% và inference đắt hơn flat. Graph/Hybrid hiện không đáng làm mặc định: graph đạt 74%, hybrid 82%, trong khi chi phí mỗi câu lần lượt khoảng gấp 2,0 và 2,2 lần flat theo cấu hình giá này.
