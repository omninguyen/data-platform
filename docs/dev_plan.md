# Kế hoạch triển khai

> Kế hoạch theo phase, bám theo `docs/system-design.md` (gọi tắt là **TK**, ví dụ TK §3.4). Mỗi phase có: mục tiêu, công việc, đầu ra, tiêu chí hoàn thành (DoD) và phụ thuộc.

---

## 1. Tổng quan

| Phase | Tên | Thuộc | Ước lượng* | Phụ thuộc |
|---|---|---|---|---|
| P0 | Khởi tạo dự án | Core | 0,5 tuần | — |
| P1 | Dữ liệu (MusicBrainz + Wikidata) | Core | 2 tuần | P0 |
| P2 | Ontology | Core | 1,5 tuần | P1 |
| P3 | Benchmark | Core | 2 tuần | P2 |
| P4 | Liên kết thực thể (EL) | Core | 1,5 tuần | P1, P2 |
| P5 | Pipeline Text-to-SQL (C1–C4) | Core | 2 tuần | P2, P4 |
| P6 | Harness đánh giá + thực nghiệm | Core | 2 tuần | P3, P5 |
| P7 | Demo Streamlit | Core | 0,5 tuần | P5 |
| **M1** | **Khóa số liệu core** | | | P6, P7 |
| P8 | Web React + FastAPI | Mở rộng | 1,5 tuần | M1 |
| P9 | Phân giải thực thể (ER) | Mở rộng | 2,5 tuần | M1 |

\* Ước lượng thô cho 1 người làm toàn thời gian; tổng core ≈ 12 tuần, mở rộng ≈ 4 tuần. Điều chỉnh sau P1 khi đã biết kích thước dữ liệu thật.

```mermaid
flowchart LR
  P0 --> P1 --> P2
  P2 --> P3
  P2 --> P4
  P1 --> P4
  P4 --> P5
  P2 --> P5
  P3 --> P6
  P5 --> P6
  P5 --> P7
  P6 --> M1((M1<br/>khóa số liệu))
  P7 --> M1
  M1 --> P8
  M1 --> P9
```

Chạy song song được: **P3 ∥ P4** (sau P2), **P7 ∥ P6** (sau P5), **P8 ∥ P9** (sau M1).

**Trước P1** phải chốt 4 quyết định ở TK §12 (quy mô dữ liệu, quy ước "bài hát/album/đến từ", mô hình + ngân sách, ngữ cảnh cho C1/C2).

---

## 2. Quy ước làm việc

| Mục | Quy ước |
|---|---|
| Nhánh | `<loại>/<chủ đề>` ngắn: `feat/etl`, `feat/ontology`, `fix/fts-index`, `docs/...` |
| Commit | `<loại>: <mô tả ngắn tiếng Việt>`; tác giả là chủ repo, Claude là đồng tác giả |
| PR | Mỗi phase 1–3 PR; mô tả ngắn, gạch đầu dòng |
| Môi trường | Python 3.11+, `uv` quản lý môi trường, `ruff` (lint + format), `pytest` |
| Dữ liệu | `data/` trong `.gitignore`; chỉ commit script, cấu hình, ontology, benchmark |
| Tái lập | Mọi tham số trong `configs/*.yaml`; ghi ngày dump + hash file vào `data/MANIFEST.json` |

---

## 3. Chi tiết từng phase

### P0. Khởi tạo dự án

**Mục tiêu**: khung repo chạy được lint, test, CI.

- [ ] Cấu trúc thư mục theo TK §10
- [ ] `pyproject.toml` (uv), `ruff`, `pytest`, `.gitignore` (`data/`, `.cache/`)
- [ ] GitHub Actions: lint + unit test (không cần dữ liệu thật)
- [ ] `configs/` mẫu: `models.yaml`, `experiment.yaml`, `app.yaml`
- [ ] Fixture DuckDB nhỏ (vài chục dòng mỗi bảng, sinh từ script) cho test

**Đầu ra**: repo khung, CI xanh.
**DoD**: `uv run pytest` và `uv run ruff check` chạy xanh cả ở máy và trên CI.

---

### P1. Dữ liệu

**Mục tiêu**: `data/mb.duckdb` đầy đủ, đúng, tái lập được (TK §2).

**P1a. MusicBrainz**
- [ ] `etl/download.py`: tải `mbdump.tar.bz2` (+ `mbdump-derived.tar.bz2` cho `release_group_meta`), ghi hash vào `MANIFEST.json`
- [ ] `etl/load_musicbrainz.py`: đọc định dạng `COPY` (tắt quote/escape, unescape cột text) → Parquet → DuckDB; chỉ khai báo PK
- [ ] Kiểm tra số dòng mỗi bảng khớp `wc -l`
- [ ] `ontology/fk.yaml` từ `CreateFKConstraints.sql`; `etl/validate_fk.py` kiểm tra bằng anti-join
- [ ] `etl/build_area_ancestor.py`: bao đóng `part of`, có dòng `depth = 0`, xác minh chiều bằng cặp Hà Nội ⊂ Việt Nam
- [ ] `etl/build_artist_stats.py`: `recording_count`, `release_group_count` từ dump gốc → `idx.artist_stats`
- [ ] (Chỉ khi cắt lát) `etl/slice.py` theo đúng TK §2.2

**P1b. Wikidata**
- [ ] `etl/fetch_wikidata.py`: item có P434 → nhãn/bí danh `vi`, `en`, ngôn ngữ gốc; phân trang, cache kết quả thô
- [ ] Nối `artist.gid` (qua `artist_gid_redirect`) → `ext.artist_alias_vi`; thêm FK `artist_id → artist.id` vào `fk.yaml`
- [ ] Tải thêm mã ISO quốc gia `P297` và `P773` (dùng ở P9)
- [ ] Tên tiếng Việt của khu vực và ngôn ngữ (CLDR + `area_alias` locale `vi`)

**P1c. Báo cáo dữ liệu**
- [ ] Notebook thống kê: số dòng, phân bố nghệ sĩ theo quốc gia, số nghệ sĩ Việt, số nghệ sĩ có nhãn `vi`, số tên Hán-Việt khác tên MB, mức độ trùng tên

**Đầu ra**: `mb.duckdb`, `MANIFEST.json`, `fk.yaml`, notebook thống kê.
**DoD**: `validate_fk.py` không lỗi; số dòng khớp file gốc; nạp lại từ đầu bằng một lệnh (`make data` hoặc `uv run etl/all.py`).
**Rủi ro**: thiếu RAM → chuyển phương án cắt lát (TK §2.2); SPARQL timeout → chia lô nhỏ, dự phòng QLever / JSON dump.

---

### P2. Ontology

**Mục tiêu**: ontology YAML phủ toàn bộ bảng lõi, compiler + `OntologyService` có test (TK §3).

- [ ] `ontology/schema.py`: Pydantic cho lớp, thuộc tính, quan hệ, path có biến vai trò (`{src}`, `{dst}`, `{$x}`)
- [ ] `ontology/musicbrainz.yaml`: ~11 lớp, các quan hệ chính, mô tả tiếng Việt, từ kích hoạt, `name_sources`, giá trị chuẩn của bảng tra cứu
- [ ] `ontology/compiler.py`:
  - [ ] `MultiDiGraph` lưu trữ → `Graph` đơn vô hướng để tìm đường
  - [ ] Sao quan hệ lớp cha xuống lớp con (không có cạnh `subclass_of`)
  - [ ] Sinh prompt snippet, tài liệu schema cho retrieval (C2), đặc tả chỉ mục tên (EL)
- [ ] Trọng số cạnh tìm đường = `10 + physical_joins` (TK §3.3)
- [ ] `ontology/service.py`: `connect(ConceptQuery)` cho đủ 4 trường hợp (1 biến; cạnh có `rel`; tìm đường 2 biến / Steiner ≥ 3 biến; join bảng tra cứu cho thuộc tính); tìm đường trên đồ thị biến (mỗi biến một bản sao nút lớp); sinh alias duy nhất
- [ ] Biên dịch `JoinPlan` → SQL: duyệt BFS, phát path xuôi / ngược / đóng chu trình (TK §3.4)
- [ ] `ontology/validate.py`: bảng/cột tồn tại, mỗi path `SELECT 1 ... LIMIT 1` trả 1 dòng, khớp FK, lớp con khác rỗng, mọi biểu thức dùng placeholder (`{self}`, `{src}`, `{dst}`, `{$x}`), bảng của mỗi path tạo thành cây
- [ ] Test cho các ca khó: tự join thành viên–nhóm, `composer` + `lyricist` cùng lúc, hai `NgheSi` khác vai trò, cạnh phải phát ngược, đóng chu trình, hai biến cùng lớp chưa nối, 2 biến `NgheSi` cùng lọc giới tính
- [ ] Test trọng số: `CaNhan → NhomNhac` chọn `la_thanh_vien_cua` (1 bước) chứ không chọn đường vòng 2 bước

**Đầu ra**: `musicbrainz.yaml`, compiler, service, validator, test.
**DoD**: validator xanh trên `mb.duckdb`; SQL sinh từ `JoinPlan` của các ca khó chạy được và trả đúng kết quả kiểm tay.
**Lưu ý**: **đóng băng ontology** trước khi viết câu test ở P3; mọi thay đổi sau đó ghi vào `ontology/CHANGELOG.md`.

---

### P3. Benchmark

**Mục tiêu**: 150 câu tiếng Việt có SQL chuẩn + tập dev EL (TK §6).

- [ ] Hướng dẫn gán nhãn (`benchmark/GUIDELINES.md`): quy ước "bài hát/album/đến từ", chỉ `SELECT` cột được hỏi, không hòa hạng ở biên `LIMIT`
- [ ] `benchmark/templates/`: SQL mẫu có tham số theo từng đường ontology 1–4 bước
- [ ] `benchmark/build.py`: điền thực thể, LLM soạn nháp câu hỏi → người sửa
- [ ] ~30% câu viết tay hoàn toàn
- [ ] `benchmark/check.py`: chạy được, khác rỗng, tất định, `ORDER BY` khi có `LIMIT`, không hòa hạng ở biên, `gold_tables/columns/physical_joins` khớp `sqlglot`, gold trả < 1000 dòng
- [ ] Gắn thẻ (`entity`, `han_viet`, `homonym`, `no_diacritics`, `link_table`, …); cân bằng 3 tầng join
- [ ] Chia dev ~30 / test ~120
- [ ] Tập dev EL ~200–300 mention (có ~15% NIL); thực thể không giao với thực thể của test Text-to-SQL (`check.py` kiểm tra)
- [ ] (Nếu có người thứ hai) gán nhãn chéo ~20% để đo đồng thuận

**Đầu ra**: `benchmark/questions.jsonl`, `benchmark/el_dev.jsonl`, guidelines.
**DoD**: `check.py` xanh; mỗi tầng ~50 câu; mỗi tầng đều có các thẻ chính.

---

### P4. Liên kết thực thể

**Mục tiêu**: pipeline EL có báo cáo trên dev EL (TK §4).

- [ ] `etl/build_name_index.py`: `idx.entity_name` (tên, bí danh, `ext.artist_alias_vi`, tên tiếng Việt khu vực/ngôn ngữ), khóa `name_norm` / `name_ascii`
- [ ] FTS: `create_fts_index(..., stemmer='none', stopwords='none')`
- [ ] Embedding cho nghệ sĩ có ≥ 1 bản thu **hoặc** ≥ 1 tác phẩm **hoặc** có trong `ext.artist_alias_vi` (BGE-M3 hoặc multilingual-e5) + chỉ mục VSS/FAISS
- [ ] `el/normalize.py` (NFC, gạch nối U+2010…, `đ→d`) + test
- [ ] `el/mention.py`: mô hình cố định, structured output, cache; dự phòng gazetteer
- [ ] `el/candidates.py`: exact / FTS / fuzzy / embedding
- [ ] `el/rank.py`: lọc cứng theo lớp khi có từ kích hoạt, đặc trưng mềm theo ngữ cảnh, NIL + mơ hồ
- [ ] Chính sách đầu ra theo lớp (ép `id` / qua `work` / theo tên), TK §4.2
- [ ] Báo cáo trên dev EL: Recall@k ứng viên, Accuracy@1, NIL accuracy; ablation (bí danh vi, ràng buộc kiểu, từng kênh ứng viên)

**Đầu ra**: module `el/`, chỉ mục trong `idx`, báo cáo dev.
**DoD**: Recall@10 và Accuracy@1 trên dev EL được ghi lại kèm cấu hình; ngưỡng NIL/δ đã chốt.

---

### P5. Pipeline Text-to-SQL

**Mục tiêu**: 4 chiến lược + biến thể dùng chung một khung (TK §5).

- [ ] `t2s/llm.py`: client OpenAI-compatible (API + vLLM/Ollama), cache theo `sha256(model, prompt, params)`
- [ ] `t2s/prompt.py`: khung prompt chung, 3 few-shot cố định, khối giá trị chuẩn bảng tra cứu
- [ ] `t2s/guard.py` + `t2s/executor.py`: cấu hình DuckDB an toàn (TK §8.4), chỉ `SELECT`/`WITH`, `LIMIT`, timeout, cursor riêng
- [ ] Unit test: 2 cursor song song, `interrupt()` chỉ hủy truy vấn chậm; đọc file / `getenv` bị chặn
- [ ] DDL Text-to-SQL loại `artist_gid_redirect`, `iso_3166_3`, `ext.wd_*`, `idx.*`
- [ ] Vòng tự sửa: chỉ khi lỗi; log `sql_initial` / `sql_final`
- [ ] Chiến lược:
  - [ ] C1 full schema
  - [ ] C2 retrieval (viết lại truy vấn, truy xuất 2 vòng, lọc)
  - [ ] C3 ontology (`ConceptQuery` → `connect` → gợi ý join), luôn kèm bảng tên của các lớp trong plan; retry 1 lần rồi fallback C1 với cờ `fallback_to_c1`
  - [ ] C3-FK (đường ngắn nhất trên đồ thị FK)
  - [ ] C4 = C3 + EL; C1+EL; C2+EL
- [ ] Chạy end-to-end 1 mô hình trên dev, đo token và số lời gọi từng chiến lược

**Đầu ra**: module `t2s/`, kết quả dev đầu tiên.
**DoD**: cả 7 chiến lược chạy hết dev không crash; trace đầy đủ trong JSONL; ước lượng lại ngân sách cho test từ số token đo được.

---

### P6. Harness đánh giá + thực nghiệm

**Mục tiêu**: bảng kết quả đầy đủ + phân tích lỗi (TK §7).

- [ ] `eval/run.py`: chạy lưới mô hình × chiến lược × câu, song song có giới hạn, resume được
- [ ] `eval/metrics/`:
  - [ ] EX@initial / EX@final (đúng số cột, ghép cột O(m²), tolerance số)
  - [ ] Table/Column P/R/F1 (loại bảng tên), context recall/precision, tỷ lệ nén token, tỷ lệ fallback
  - [ ] Join-edge F1, exact path match
  - [ ] EL metrics, độ trễ p50/p95, chi phí
- [ ] Test đơn vị cho bộ chấm EX (cột thừa, hoán vị cột, hai cột cùng chữ ký, **tráo dòng** `[(A,1),(B,2)]` vs `[(A,2),(B,1)]`, `ORDER BY`, số thực)
- [ ] Chốt tham số trên dev → **chạy test một lần**
- [ ] `eval/stats.py`: McNemar + Holm–Bonferroni cho 5 giả thuyết; bootstrap CI
- [ ] Phân loại lỗi bán tự động + gán tay phần còn lại
- [ ] `eval/analysis.ipynb`: EX theo tầng join × chiến lược × mô hình; join vật lý vs bước ontology; nhóm `han_viet` tách riêng

**Đầu ra**: `results/*.jsonl`, bảng kết quả, biểu đồ, ma trận lỗi.
**DoD**: đủ lưới trên test; mọi số liệu trong báo cáo sinh lại được bằng một lệnh từ cache.

---

### P7. Demo Streamlit

**Mục tiêu**: demo core dùng chung pipeline (TK §8).

- [ ] `app/streamlit_app.py`: ô câu hỏi, chọn chiến lược/mô hình
- [ ] Panel thực thể (top-k, chọn lại → chạy lại từ bước chọn schema)
- [ ] Panel ontology (`streamlit-agraph`, tô sáng đường/cây)
- [ ] Panel SQL + bảng kết quả + thời gian từng giai đoạn
- [ ] Bộ câu demo chuẩn bị sẵn (lấy từ dev, không lấy từ test)

**Đầu ra**: app chạy local bằng một lệnh.
**DoD**: đi hết luồng hỏi → kết quả cho 5 câu demo, có câu mơ hồ cần chọn lại thực thể.

---

### M1. Khóa số liệu core

- [ ] Gắn tag git `core-results-v1` (code + config + `MANIFEST.json`)
- [ ] Lưu cache LLM và `results/` (ngoài git, ghi đường dẫn và hash)
- [ ] Viết xong chương thực nghiệm core

Chỉ bắt đầu P8/P9 sau mốc này.

---

### P8. Web React + FastAPI (mở rộng)

- [ ] `app/api/`: `/ask` (SSE theo giai đoạn), `/disambiguate`, `/sql/run`, `/ontology`, `/entity/{class}/{id}`
- [ ] `app/web/`: React + Vite + Cytoscape.js; 4 panel như P7 + so sánh song song 2 chiến lược + sửa SQL
- [ ] Dùng chung guard/executor của P5

**DoD**: tính năng ngang P7, thêm so sánh song song; chạy bằng `docker compose up` hoặc 2 lệnh.

---

### P9. Phân giải thực thể (mở rộng)

**Mục tiêu**: P/R/F1 cho luật / embedding / ML × có / không ontology, và bí danh mới đo được tác động (TK §9).

- [ ] `er/gold.py`: làm sạch P434 (redirect, `multi_gold`, `dup_item`), kiểm tay 100 cặp, chia train/dev/test, mô phỏng NIL
- [ ] Lấy nhóm U: danh sách QID nghề/lớp nhóm → truy vấn `VALUES`
- [ ] `er/records.py`: bản ghi chuẩn hóa, quốc gia theo mã ISO (3166-1 / 3166-3)
- [ ] `er/blocking.py`: khóa tên, MinHash LSH, ANN (384 chiều, float16, IVF-PQ); tinh khóa phổ biến; đo pair completeness / reduction ratio
- [ ] `er/features.py`: nhóm cơ bản + nhóm ontology, có cờ thiếu; độ phổ biến từ `idx.artist_stats`
- [ ] Kiểm chứng mâu thuẫn cứng trên dev trước khi viết luật
- [ ] `er/matchers/`: luật R1–R3, embedding, LightGBM + logistic (hiệu chỉnh isotonic)
- [ ] `er/assign.py`: ghép 1–1 + NIL; chạy U trên toàn bộ *M*, hậu xử lý gắn cờ `possible_dup_item` cho cặp rơi vào MBID đã có P434
- [ ] `er/evaluate.py`: P/R/F1, PR/AUC-PR, NIL accuracy, theo tầng, ablation từng đặc trưng ontology
- [ ] `er/enrich.py` + `er/audit.py`: sinh bí danh từ U, kiểm tay 100 cặp (Wilson CI)
- [ ] Mô phỏng tác động lên EL: mức (a) / (b) / (c)

**DoD**: bảng kết quả 3 × 2; số liệu tác động lên EL; bí danh mới chỉ nhập vào hệ thống nếu cận dưới precision ≥ 0,9.

---

## 4. Viết báo cáo (song song)

| Khi xong | Viết chương |
|---|---|
| P1–P2 | Dữ liệu, ontology |
| P3 | Benchmark |
| P4–P5 | Phương pháp (EL, 4 cấu hình) |
| P6 / M1 | Thực nghiệm, phân tích lỗi |
| P9 | Mở rộng ER |

---

## 5. Kiểm soát rủi ro theo phase

| Rủi ro | Phát hiện ở | Phản ứng |
|---|---|---|
| Thiếu RAM khi nạp đủ dữ liệu | P1 | Chuyển phương án cắt lát TK §2.2 |
| Ít nghệ sĩ Việt / ít nhãn `vi` | P1c | Tăng tỷ trọng nghệ sĩ quốc tế và nhóm Hán-Việt trong benchmark |
| Ontology phải sửa nhiều sau khi viết câu test | P3 | Ghi `CHANGELOG.md`, báo cáo trung thực trong luận văn |
| Recall EL thấp | P4 | Bổ sung kênh ứng viên / nguồn bí danh trước khi sang P5 |
| Chi phí API vượt dự kiến | P5 | Giảm lưới (bỏ C3-FK hoặc 1 mô hình) theo ước lượng từ dev |
| Trễ tiến độ core | M1 | Cắt P8 trước, giữ P9 ở mức tối thiểu (luật + ML, không ANN) |
