# Thiết kế hệ thống: Lớp Ontology cho Text-to-SQL và Liên kết thực thể trên MusicBrainz

> Tài liệu thiết kế cho đồ án. Phạm vi: dữ liệu → ontology → liên kết thực thể → Text-to-SQL (4 cấu hình) → khung thực nghiệm → web demo → mở rộng phân giải thực thể Wikidata ↔ MusicBrainz.

---

## 0. Mục tiêu thiết kế

| # | Mục tiêu | Hệ quả thiết kế |
|---|----------|-----------------|
| G1 | **Một nguồn sự thật** về ngữ nghĩa schema, dùng chung cho Text-to-SQL, liên kết thực thể (EL) và phân giải thực thể (ER) | Ontology viết bằng YAML, biên dịch thành đồ thị + prompt + chỉ mục tên; mọi module đọc qua `OntologyService` |
| G2 | **So sánh công bằng** giữa 4 cấu hình | Cùng LLM, cùng prompt khung, cùng bộ sinh SQL/tự sửa lỗi; chỉ thay khối "ngữ cảnh schema". Mô tả tiếng Việt và giá trị chuẩn của bảng tra cứu được cấp cho *mọi* cấu hình (xem §5.6) |
| G3 | **Phân tích lỗi được** theo số bước join | Mọi lần chạy lưu đầy đủ trung gian (schema đã chọn, đường join, thực thể, SQL, kết quả, thời gian) vào JSONL |
| G4 | **Tái lập được** | Snapshot dữ liệu cố định, cache lời gọi LLM theo hash prompt, temperature 0, cấu hình chạy bằng file YAML |
| G5 | **Demo được** | Cùng pipeline phục vụ cả harness đánh giá và web app (không viết hai lần) |

---

## 1. Kiến trúc tổng thể

```mermaid
flowchart LR
  subgraph Offline["Offline (dựng một lần)"]
    MB[(MusicBrainz dump<br/>TSV)] --> ETL[ETL nạp DuckDB<br/>+ cắt lát dữ liệu]
    WD[(Wikidata<br/>SPARQL / dump)] --> WDE[Trích nhãn vi,<br/>bí danh, P434]
    ETL --> DB[(mb.duckdb)]
    WDE --> DB
    ONT[ontology/*.yaml] --> OC[Ontology compiler<br/>+ validator]
    DB --> OC
    OC --> OG[Đồ thị ontology<br/>+ prompt snippets]
    OC --> NI[Chỉ mục tên<br/>FTS + embedding]
    OC --> SI[Chỉ mục schema<br/>cho retrieval]
  end

  subgraph Online["Pipeline hỏi đáp"]
    Q[Câu hỏi tiếng Việt] --> EL[Liên kết thực thể]
    Q --> SL{Chiến lược<br/>schema linking}
    EL --> SL
    SL -->|C1 Full| CTX[Ngữ cảnh schema]
    SL -->|C2 Retrieval| CTX
    SL -->|C3 Ontology path| CTX
    SL -->|C4 Ontology + EL| CTX
    CTX --> GEN[LLM sinh SQL]
    GEN --> EXE[Guard + thực thi DuckDB<br/>+ tự sửa 1 vòng]
    EXE --> OUT[Kết quả + vết suy luận]
  end

  OG --> SL
  NI --> EL
  SI --> SL
  DB --> EXE
  OUT --> APP[Web app]
  OUT --> EVAL[Harness đánh giá]
```

Các thành phần chính:

| Thành phần | Vai trò | Công nghệ đề xuất |
|---|---|---|
| Data layer | CSDL MusicBrainz (đầy đủ hoặc cắt lát, §2.2) + bảng mở rộng Wikidata | DuckDB (file `.duckdb`), Parquet làm định dạng trung gian |
| Ontology layer | Khái niệm, thuộc tính, quan hệ, đường join chuẩn, mô tả tiếng Việt, từ kích hoạt kiểu | YAML + Pydantic (schema), `networkx` (đồ thị), tùy chọn xuất OWL/Turtle bằng `rdflib` để minh họa |
| Entity linking | Phát hiện mention → sinh ứng viên → lọc kiểu → xếp hạng → NIL | DuckDB FTS (BM25), `rapidfuzz`, embedding đa ngữ (BGE-M3 / multilingual-e5), DuckDB VSS hoặc FAISS |
| Schema linking | 4 chiến lược cắm-rút được (Strategy pattern) | Python |
| SQL generation | Prompt builder + LLM client + guard + executor | Client OpenAI-compatible (dùng chung cho API và vLLM/Ollama), `sqlglot` |
| Evaluation | Chạy lưới cấu hình × mô hình × câu hỏi, tính metric, phân tích | Python, JSONL, pandas, notebook |
| Web app | Hỏi đáp + hiển thị SQL, kết quả, đường đi ontology, thực thể | Core: Streamlit; mở rộng: FastAPI + React/Vite + Cytoscape.js (§8) |

---

## 2. Tầng dữ liệu

### 2.1 Chọn bảng (~42 bảng, trong đó ~40 bảng đưa vào Text-to-SQL)

| Nhóm | Bảng | Ghi chú cho LLM / ontology |
|---|---|---|
| Nghệ sĩ | `artist`, `artist_type`, `gender`, `artist_alias`, `artist_gid_redirect` | `artist.type` → Person/Group/Orchestra/Choir…; ngày tháng tách `begin_date_year/month/day`; chú thích phân biệt nằm ở cột `comment`; `gender` gồm Male/Female/Non-binary/Other/Not applicable |
| Ghi danh nghệ sĩ | `artist_credit`, `artist_credit_name` | **Bẫy lớn**: recording/release/release_group/track không trỏ thẳng tới `artist` mà qua `artist_credit` |
| Khu vực | `area`, `area_type`, `area_alias`, `iso_3166_1`, `iso_3166_3`, `country_area`, `l_area_area`, `area_ancestor`* | Phân cấp thành phố → tỉnh → quốc gia. Tên gốc là tiếng Anh (`Vietnam`, `South Korea`): tên tiếng Việt lấy từ `area_alias` (locale `vi`) và bổ sung từ CLDR/Wikidata vào `idx.entity_name` |
| Hãng đĩa | `label`, `label_type`, `label_alias` | |
| Phát hành | `release_group`, `release_group_primary_type`, `release_group_secondary_type`, `release_group_secondary_type_join`, `release_group_meta`, `release`, `release_status`, `release_country`, `release_unknown_country`, `release_label`, `medium`, `medium_format`, `track` | "album" ≈ `release_group` có primary type = Album, **không** phải `release`. `release`/`release_group` **không có cột năm**: ngày phát hành nằm ở `release_country.date_*` và `release_unknown_country.date_*`; năm phát hành đầu tiên của album ở `release_group_meta.first_release_date_*` |
| Bản thu | `recording` | "bài hát" trong câu hỏi có thể là recording hoặc work |
| Tác phẩm | `work`, `work_type`, `work_language`, `language` | Ngôn ngữ của tác phẩm nằm ở bảng nối `work_language` (một tác phẩm có thể nhiều ngôn ngữ). Tên ngôn ngữ là tiếng Anh (`Vietnamese`): tên tiếng Việt ("tiếng Việt") đưa vào `idx.entity_name` từ CLDR |
| Quan hệ | `link`, `link_type`, `l_artist_artist`, `l_artist_work`, `l_recording_work` | **Bẫy lớn**: cột `entity0/entity1` + lọc `link_type.name` (`member of band`, `composer`, `lyricist`, `performance`…) |
| Mở rộng | `ext.artist_alias_vi` | Bí danh tiếng Việt từ Wikidata (§2.4); FK `artist_id → artist.id` khai báo trong `fk.yaml` |

Số bảng tăng so với mức 20–30 bảng lõi trong proposal chủ yếu do các bảng tra cứu nhỏ. **Không đưa vào DDL Text-to-SQL** (chỉ phục vụ ETL/EL/ER): `artist_gid_redirect`, `iso_3166_3`, các bảng staging `ext.wd_*`, và toàn bộ schema `idx`.

\* `area_ancestor(area, ancestor, depth)` là bảng **dẫn xuất** (bao đóng bắc cầu của quan hệ `part of` trong `l_area_area`), materialize một lần lúc ETL. Nó nằm trong schema mà **mọi** cấu hình đều thấy, để câu hỏi kiểu "nghệ sĩ đến từ Việt Nam" không phụ thuộc vào việc LLM tự viết đệ quy. Hai chi tiết bắt buộc:
- Có dòng tự trỏ `(area, area, 0)`, để nghệ sĩ gắn thẳng với khu vực cấp quốc gia không bị rớt khi lọc `depth >= 0`.
- Chiều của `part of` (`entity0` là cha hay con) được xác minh bằng một cặp biết trước (Hà Nội ⊂ Việt Nam) trong validator, không đoán.

`release_group_meta` thuộc bản dump phụ `mbdump-derived.tar.bz2`; nếu không dùng bản này thì tự tính `first_release_date` = ngày nhỏ nhất trên `release_country` ∪ `release_unknown_country`.

Những bẫy trên chính là thứ ontology cần "che": mỗi bẫy là một quan hệ ngữ nghĩa ngắn (1 cạnh ontology) nhưng cần 2–4 join vật lý.

### 2.2 Quy mô dữ liệu

**Mặc định: nạp toàn bộ các bảng đã chọn** (không cắt dòng). DuckDB xử lý được hàng chục triệu dòng trên máy ≥ 16 GB RAM. Giữ đầy đủ tránh được hai lỗi mà cắt lát gây ra:
- **Đứt đường multi-hop**: ví dụ nghệ sĩ ngoài tập giữ lại trình bày tác phẩm của nghệ sĩ trong tập → câu hỏi "ai đã thu âm bài X" trả thiếu.
- **Rò rỉ trong ER (§9)**: nếu chỉ giữ bản thu/quan hệ của nghệ sĩ có P434, thì "có bản thu" gần như đồng nghĩa với "là cặp đúng", mô hình học quy luật giả.

**Phương án dự phòng khi thiếu RAM** (cắt lát), bắt buộc tuân theo:
1. Giữ đầy đủ `artist`, `artist_alias`, `area*`, `label*`, `work`, `l_artist_artist`, các bảng tra cứu, `link_type`.
2. Tập hạt giống S = nghệ sĩ có P434 ∪ nghệ sĩ thuộc Việt Nam ∪ mẫu ngẫu nhiên phân tầng theo số phát hành.
3. Giữ khối phát hành/bản thu của S, **mở rộng 1 bước**: thêm mọi bản thu của tác phẩm do S sáng tác, và mọi phát hành chứa các bản thu đó.
4. Đặc trưng độ phổ biến (`recording_count`, `release_group_count`) **luôn tính từ dump gốc chưa cắt**, lưu ở `idx.artist_stats` (không đưa vào ngữ cảnh Text-to-SQL).
5. Kiểm tra toàn vẹn tham chiếu sau khi cắt (`validate_fk.py`).

Benchmark chạy trên **một snapshot cố định** (ghi rõ ngày dump và hash file).

### 2.3 ETL

- Nguồn: bản dump PostgreSQL của MusicBrainz (`mbdump.tar.bz2`, file TSV không header, `\N` là NULL). Lấy định nghĩa cột từ `CreateTables.sql` trong repo `musicbrainz-server`.
- Định dạng: file `mbdump` là **PostgreSQL `COPY` text format** (escape bằng backslash: `\\`, `\t`, `\n`, `\r`), **không** phải CSV theo RFC 4180. Nạp bằng `read_csv(..., delim='\t', header=false, quote='', escape='', nullstr='\N', columns={...})`, rồi unescape các cột text, ghi ra Parquet. Kiểm tra số dòng khớp với `wc -l` của file gốc.
- Ràng buộc: chỉ khai báo `PRIMARY KEY`; **không** khai báo `FOREIGN KEY` khi nạp (rất chậm và tốn RAM với hàng chục triệu dòng). Danh sách FK lấy từ `CreateFKConstraints.sql` của MusicBrainz, lưu ở `ontology/fk.yaml`; validator kiểm tra FK bằng truy vấn anti-join, và mọi module cần đồ thị FK đọc từ file này.
- Schema trong DuckDB:
  - `main`: các bảng MusicBrainz (giữ **tên gốc**, không đổi tên, để giữ độ khó thật).
  - `ext`: dữ liệu Wikidata. Chỉ `artist_alias_vi` được đưa vào Text-to-SQL; `wd_artist`, `wd_label_vi`, `wd_alias_vi` là bảng staging nội bộ.
  - `idx`: chỉ mục phục vụ EL (`entity_name`, `artist_stats`, embedding), không đưa vào ngữ cảnh Text-to-SQL.
- Chuẩn hóa ký tự khi build chỉ mục (không sửa dữ liệu gốc): MusicBrainz dùng dấu gạch nối U+2010 (`‐`) và nháy cong (`’`) theo style guide, ví dụ tên có thể là `Sơn Tùng M‐TP`. Bộ chuẩn hóa phải gộp các biến thể này.

### 2.4 Dữ liệu Wikidata

Truy vấn SPARQL (chạy theo lô, phân trang để tránh timeout) lấy các item có `P434` (MusicBrainz artist ID):

```sparql
SELECT ?item ?mbid ?labelVi ?aliasVi ?labelEn ?descVi WHERE {
  ?item wdt:P434 ?mbid .
  OPTIONAL { ?item rdfs:label ?labelVi FILTER(LANG(?labelVi) = "vi") }
  OPTIONAL { ?item skos:altLabel ?aliasVi FILTER(LANG(?aliasVi) = "vi") }
  OPTIONAL { ?item rdfs:label ?labelEn FILTER(LANG(?labelEn) = "en") }
  OPTIONAL { ?item schema:description ?descVi FILTER(LANG(?descVi) = "vi") }
}
```

Bảng kết quả `ext.artist_alias_vi(artist_id, alias, source='wikidata', qid, is_label)` nối với `artist.gid = mbid`. Giá trị lớn nhất nằm ở **nghệ sĩ nước ngoài có tên Hán-Việt** (ví dụ Châu Kiệt Luân ↔ Jay Chou / 周杰倫, Đặng Lệ Quân ↔ Teresa Teng): MusicBrainz gần như không có các tên này, nên đây là nhóm câu hỏi kiểm tra rõ đóng góp của bí danh tiếng Việt.

Cho phần mở rộng (§9) cần thêm: item **không có** `P434` nhưng có nhãn `vi`; nhãn/bí danh `en` và ngôn ngữ gốc (`zh`, `ja`, `ko`…); thuộc tính `P31`, `P106`, `P21`, `P27`, `P495`/`P740` (xuất xứ nhóm), `P569/P570`, `P571`, `P463/P527`, và mã ISO của quốc gia: `P297` (ISO 3166-1) và `P773` (ISO 3166-3, cho quốc gia cũ). **Không** dùng `P434` làm đặc trưng.

---

## 3. Tầng Ontology

### 3.1 Mô hình khái niệm

```mermaid
classDiagram
  class NgheSi { Artist }
  class CaNhan { Person }
  class NhomNhac { Group }
  class KhuVuc { Area }
  class QuocGia { Country }
  class HangDia { Label }
  class Album { ReleaseGroup }
  class BanPhatHanh { Release }
  class BanThu { Recording }
  class TacPham { Work }
  class NgonNgu { Language }

  NgheSi <|-- CaNhan
  NgheSi <|-- NhomNhac
  KhuVuc <|-- QuocGia
  CaNhan --> NhomNhac : la_thanh_vien_cua
  NgheSi --> KhuVuc : den_tu
  NgheSi --> BanThu : trinh_bay
  NgheSi --> Album : phat_hanh
  NgheSi --> TacPham : sang_tac / viet_loi
  BanThu --> TacPham : la_ban_thu_cua
  Album --> BanPhatHanh : co_phien_ban
  BanPhatHanh --> HangDia : do_hang_phat_hanh
  BanPhatHanh --> QuocGia : phat_hanh_tai
  BanPhatHanh --> BanThu : chua_bai
  TacPham --> NgonNgu : viet_bang
  KhuVuc --> KhuVuc : thuoc
```

Ba loại phần tử:

- **Lớp (Class)**: ánh xạ tới một bảng + điều kiện lọc tùy chọn. Ví dụ `NhomNhac` = `artist` với `artist.type` → `artist_type.name = 'Group'`; `Album` = `release_group` với primary type `Album`. Nhờ vậy *lớp con là ràng buộc*, không phải bảng mới. Quy ước: `Album` **không** loại secondary type (Live, Compilation…) trừ khi câu hỏi nói rõ ("album phòng thu" → không có secondary type).
- **Thuộc tính dữ liệu (DataProperty)**: ánh xạ tới cột (hoặc biểu thức), kèm kiểu, mô tả tiếng Việt, từ đồng nghĩa, giá trị mẫu/miền giá trị (enum).
- **Quan hệ (ObjectProperty)**: có domain, range, tên tiếng Việt, từ đồng nghĩa, và **đường join chuẩn** = dãy bước join vật lý + điều kiện lọc. Một cặp lớp có thể có nhiều quan hệ (NgheSi–TacPham: `sang_tac`, `viet_loi`), nên quan hệ là **cạnh có tên** trong đa đồ thị.
- Quan hệ `den_tu` (NgheSi → KhuVuc) dùng `artist.area` + `area_ancestor` với `depth >= 0`. `artist.begin_area` (nơi sinh / nơi thành lập) là quan hệ riêng `sinh_ra_tai`, không gộp.

### 3.2 Định dạng YAML (nguồn sự thật)

```yaml
classes:
  NgheSi:
    table: artist
    key: artist.id
    label: artist.name
    vi: "Nghệ sĩ: cá nhân, nhóm nhạc, dàn nhạc hoặc hợp xướng"
    trigger_words: [nghệ sĩ, ca sĩ, nhạc sĩ, ban nhạc, nhóm nhạc, rapper]
    name_sources:            # dùng cho EL
      - artist.name
      - artist.sort_name
      - artist_alias.name     # join artist_alias.artist = artist.id
      - ext.artist_alias_vi.alias
    properties:
      nam_bat_dau:  { column: "{self}.begin_date_year", type: int, vi: "Năm sinh (cá nhân) hoặc năm thành lập (nhóm)" }
      gioi_tinh:    { lookup: "gender AS {$g} ON {$g}.id = {self}.gender", column: "{$g}.name", enum: [Male, Female, Non-binary, Other, Not applicable] }
  NhomNhac:
    subclass_of: NgheSi
    filter: "{self}.type IN (SELECT id FROM artist_type WHERE name = 'Group')"
    trigger_words: [nhóm nhạc, ban nhạc, band, nhóm]

relations:
  sang_tac:
    domain: NgheSi
    range: TacPham
    vi: "Nghệ sĩ là người sáng tác (soạn nhạc) cho tác phẩm"
    synonyms: [sáng tác, soạn, viết nhạc]
    path:   # {src}, {dst}: alias của hai đầu; {$x}: bảng trung gian, nhận alias riêng cho mỗi lần dùng
      - l_artist_work AS {$law} ON {$law}.entity0 = {src}.id
      - link          AS {$lk}  ON {$lk}.id = {$law}.link
      - link_type     AS {$lt}  ON {$lt}.id = {$lk}.link_type AND {$lt}.name = 'composer'
      - work          AS {dst}  ON {dst}.id = {$law}.entity1
    physical_joins: 4
  trinh_bay:
    domain: NgheSi
    range: BanThu
    vi: "Nghệ sĩ được ghi danh là người trình bày bản thu"
    path:
      - artist_credit_name AS {$acn} ON {$acn}.artist = {src}.id
      - recording          AS {dst}  ON {dst}.artist_credit = {$acn}.artist_credit
    physical_joins: 2
```

Đường join viết theo **biến vai trò** chứ không theo tên bảng, vì cùng một bảng thường xuất hiện nhiều lần trong một truy vấn:
- tự join: `CaNhan -[la_thanh_vien_cua]-> NhomNhac` (cả hai là `artist`);
- hai quan hệ `l_*` cùng lúc (`composer` và `lyricist`) → hai bộ `link`/`link_type` riêng;
- hai thực thể cùng lớp, khác vai trò ("Khánh Ly thu âm tác phẩm của Trịnh Công Sơn").

Khi render, compiler thay `{self}`/`{src}`/`{dst}` bằng alias của biến (`a1`, `w1`…) và `{$x}` bằng alias duy nhất (`law_1`, `lk_1`, `g_1`…). Quy ước áp dụng cho **mọi** biểu thức trong YAML (`path`, `filter`, `column`, `lookup`): không viết tên bảng gốc; validator từ chối biểu thức chứa tên bảng không qua placeholder.

Điều kiện join trong mỗi `path` là các phép bằng nhau giữa hai bảng (cộng điều kiện lọc cục bộ như `{$lt}.name = 'composer'`), và các bảng của path tạo thành một **cây** (validator kiểm tra: không chu trình, liên thông). Ví dụ ở `sang_tac`, `l_artist_work` là gốc nối với `artist`, `link` và `work`; `link_type` treo dưới `link`. Nhờ cấu trúc cây, compiler phát được path từ đầu bất kỳ (§3.4).

### 3.3 Ontology compiler & validator

`ontology/compiler.py` đọc YAML và sinh ra:

1. **Đồ thị ontology**, hai dạng:
   - *Lưu trữ*: `networkx.MultiDiGraph`, nút = lớp, cạnh = quan hệ có hướng và tên (kèm tên ngược, ví dụ `duoc_sang_tac_boi`). Trọng số mỗi cạnh = `10 + physical_joins`: **số bước ontology quyết định trước**, `physical_joins` chỉ phá hòa. Nếu chỉ dùng `physical_joins`, cạnh trực tiếp `CaNhan -[la_thanh_vien_cua]-> NhomNhac` (4 join) hòa với đường vòng 2 bước `CaNhan -[trinh_bay]-> BanThu <-[trinh_bay]- NhomNhac` (2 + 2 join); với trọng số mới là 14 so với 24. Có thể cộng thêm phạt cho quan hệ hiếm dùng. (C3-FK vẫn dùng trọng số 1 cho mỗi FK.)
   - *Tìm đường*: chiếu sang **`networkx.Graph` đơn, vô hướng**. Đã thử với networkx 3.7: `steiner_tree` báo `NetworkXNotImplemented` trên `MultiDiGraph`, và `shortest_simple_paths` báo lỗi tương tự trên cả `MultiGraph`. Mỗi cặp lớp còn một cạnh, trọng số = quan hệ nhẹ nhất giữa chúng; danh sách các quan hệ song song (`sang_tac`, `viet_loi`…) giữ trong thuộc tính cạnh. Sau khi có đường/cây, mỗi cạnh được bung lại thành quan hệ cụ thể: ưu tiên quan hệ LLM đã chọn, nếu không thì quan hệ nhẹ nhất, hoặc sinh k phương án khi có nhiều quan hệ song song; hướng lấy từ đồ thị lưu trữ.
   - **Kế thừa**: không có cạnh `subclass_of` trong đồ thị tìm đường (cạnh trọng số 0 sẽ tạo đường tắt sai như `CaNhan — NgheSi — NhomNhac`). Thay vào đó, lúc compile, mọi quan hệ của lớp cha được sao xuống lớp con; `filter` của lớp con trở thành điều kiện trên biến.
2. **Đồ thị FK vật lý** (đọc từ `ontology/fk.yaml`) — dùng cho C3-FK, cho phân tích, và để chứng minh rằng đường ontology hợp lệ.
3. **Prompt snippets**: văn bản gọn cho từng lớp/quan hệ (xem §5.4).
4. **Tài liệu schema** cho retrieval (C2): một document/bảng, một document/cột, gồm tên, kiểu, mô tả tiếng Việt, giá trị mẫu.
5. **Đặc tả chỉ mục tên** cho EL (từ `name_sources`).

Validator (chạy trong CI/test):
- Mọi bảng/cột được tham chiếu tồn tại trong DB.
- Mỗi `path` biên dịch thành `SELECT 1 FROM ... LIMIT 1` chạy được và trả về đúng 1 dòng (có ít nhất một bộ thỏa; không dùng `COUNT(*)` vì luôn trả 1 dòng và phải quét hết join).
- Mỗi bước join của path tương ứng với một FK thật (hoặc được đánh dấu `virtual: true` có lý do).
- Lớp con có `filter` trả về tập con khác rỗng của lớp cha.
- Chiều quan hệ `part of` của khu vực đúng với một cặp biết trước (Hà Nội ⊂ Việt Nam).

### 3.4 API của `OntologyService`

```python
class OntologyService:
    def classes(self) -> list[ClassDef]: ...
    def relations(self, src: str | None = None, dst: str | None = None) -> list[RelationDef]: ...
    def type_of_mention(self, context_words: list[str]) -> list[str]: ...   # từ kích hoạt → lớp
    def connect(self, q: ConceptQuery, k: int = 3) -> list[JoinPlan]: ...
    def render_prompt(self, plan: JoinPlan, detail: Literal["compact", "full"]) -> str: ...
    def schema_items(self, plan: JoinPlan) -> set[tuple[str, str]]: ...      # (bảng, cột) dùng để đánh giá
```

Đầu vào là **biến có kiểu**, không phải tập lớp phẳng, để hai thực thể cùng lớp không bị gộp thành một nút:

```python
class ConceptQuery(BaseModel):
    nodes: list[Var]        # [{var: "a", cls: "NgheSi", entity_id: 123 | None}, {var: "b", cls: "NgheSi"}, {var: "r", cls: "BanThu"}, {var: "w", cls: "TacPham"}]
    edges: list[Edge]       # [{src: "b", rel: "sang_tac", dst: "w"}, {src: "a", rel: "trinh_bay", dst: "r"}, ...]; rel có thể None
    properties: list[Prop]  # [{var: "a", prop: "gioi_tinh"}]
```

`connect()` xử lý theo các trường hợp:
- **1 biến, 0 quan hệ**: chỉ bảng của lớp + `filter` của lớp (nếu là lớp con).
- **Cạnh đã có `rel`**: bung thẳng đường join của quan hệ đó, alias theo biến.
- **Cạnh chưa có `rel`, hoặc các biến chưa nối với nhau**: tìm đường giữa các biến — 2 biến: k đường ngắn nhất (`nx.shortest_simple_paths`); ≥ 3 biến: cây Steiner xấp xỉ; cả hai chạy trên `Graph` đơn vô hướng (§3.3). Tìm đường chạy trên **đồ thị biến**: mỗi biến là một bản sao riêng của nút lớp (cùng các cạnh). Nhờ vậy hai biến cùng lớp (`a: NgheSi`, `b: NgheSi`) là hai nút khác nhau, đường giữa chúng luôn có ≥ 1 cạnh, không bị trả đường 0 cạnh hay bị Steiner gộp làm một. Biến trung gian sinh ra trên đường được tạo mới, không tái dùng biến đã có.
- **Thuộc tính cần bảng tra cứu** (`gioi_tinh` → `gender`, loại nghệ sĩ → `artist_type`): tự thêm join tra cứu.

Trả về `JoinPlan` = danh sách cạnh ontology (theo biến) + bảng alias + đường join vật lý đã nối + tập bảng/cột tối thiểu.

**Biên dịch `JoinPlan` thành SQL**: duyệt các cạnh theo thứ tự BFS từ một biến gốc (biến có `entity_id` nếu có, nếu không thì biến đầu tiên). Với mỗi cạnh:

| Trạng thái hai đầu | Cách phát |
|---|---|
| `{src}` đã bind, `{dst}` chưa | Phát `path` theo chiều xuôi: duyệt cây của path từ `{src}`, mỗi bảng chỉ được `JOIN` khi điều kiện `ON` của nó chỉ tham chiếu bảng đã phát |
| `{dst}` đã bind, `{src}` chưa | Như trên nhưng duyệt từ `{dst}` (chiều **ngược**); điều kiện bằng nhau đối xứng nên giữ nguyên |
| Cả hai đã bind (đóng chu trình) | Duyệt từ `{src}`, phát các bảng trung gian; không `JOIN` lại `{dst}` mà gộp điều kiện của nó vào `ON` của bảng trung gian mà nó tham chiếu |

Ví dụ ở §5.4, cạnh `b -sang_tac-> w` đến sau khi `w` đã bind → phát ngược: `JOIN l_artist_work law_2 ON law_2.entity1 = w.id JOIN link lk_2 ON lk_2.id = law_2.link JOIN link_type lt_2 ON lt_2.id = lk_2.link_type AND lt_2.name = 'composer' JOIN artist b ON b.id = law_2.entity0`.

**Khi không nối được** (không có đường, hoặc SQL lỗi sau vòng tự sửa): gọi lại bước trích `ConceptQuery` một lần, kèm thông báo lỗi; vẫn thất bại thì dùng ngữ cảnh C1 cho câu đó và ghi cờ `fallback_to_c1`. Tỷ lệ fallback được báo cáo cho từng cấu hình; EX báo cáo cả có và không tính các câu fallback.

---

## 4. Liên kết thực thể (EL)

### 4.1 Pipeline

```mermaid
flowchart LR
  Q[Câu hỏi] --> MD[1. Phát hiện mention<br/>+ kiểu thô]
  MD --> N[2. Chuẩn hóa]
  N --> CG[3. Sinh ứng viên<br/>exact / FTS / fuzzy / embedding]
  CG --> TC[4. Ràng buộc kiểu<br/>+ ngữ cảnh từ ontology]
  TC --> RK[5. Xếp hạng + NIL]
  RK --> OUT["[{mention, class, id, gid, score, top-k}]"]
```

1. **Phát hiện mention**: một lời gọi LLM với structured output trả `[{text, coarse_type, span}]`. Danh sách `coarse_type` lấy từ các lớp ontology có `name_sources`. Bước này dùng **một mô hình cố định** cho mọi thực nghiệm (không đổi theo mô hình đang benchmark), và kết quả EL được cache, nên mọi cấu hình có EL (C4, C1+EL, C2+EL) nhận **cùng** danh sách thực thể. Phương án dự phòng không dùng LLM: so khớp n-gram của câu hỏi với chỉ mục tên (gazetteer), giữ n-gram dài nhất có điểm cao.
2. **Chuẩn hóa**: Unicode NFC → lowercase → gộp gạch nối/nháy (U+2010, U+2011, U+2019 …) → bỏ dấu câu thừa → giữ **hai khóa**: `name_norm` (có dấu) và `name_ascii` (bỏ dấu, `đ→d`). Không dùng `unidecode` thẳng cho tiếng Việt vì cần kiểm soát `đ`.
3. **Sinh ứng viên** từ bảng `idx.entity_name(class, entity_id, name, name_norm, name_ascii, source, locale, is_primary, popularity)`:
   - exact trên `name_norm` và `name_ascii`;
   - BM25 qua DuckDB FTS trên `name_ascii` (bắt đảo trật tự từ, thiếu từ), tạo chỉ mục với `stemmer='none', stopwords='none'` — mặc định tiếng Anh sẽ làm rỗng tên như "The Who", "Yes", "Him";
   - fuzzy rerank top-200 bằng `rapidfuzz` (`token_sort_ratio`, Jaro-Winkler) — bắt lỗi chính tả;
   - embedding (BGE-M3 hoặc multilingual-e5) của `name + comment + loại + khu vực` (`comment` là cột chú thích phân biệt của MusicBrainz) — bắt biến thể khác chữ viết/phiên âm. Precompute cho nghệ sĩ có ≥ 1 bản thu **hoặc** ≥ 1 tác phẩm (qua `l_artist_work`, để không bỏ sót nhạc sĩ chỉ sáng tác) **hoặc** có trong `ext.artist_alias_vi`; còn lại tính khi cần cho top-50.
   - `idx.entity_name` chứa cả tên tiếng Việt của khu vực và ngôn ngữ ("Việt Nam", "Mỹ", "Hàn Quốc", "tiếng Việt") lấy từ `area_alias`, CLDR và Wikidata (§2.1).
4. **Ràng buộc kiểu & ngữ cảnh** (đây là chỗ ontology tham gia):
   - *Lọc cứng* chỉ theo lớp, và chỉ khi có từ kích hoạt rõ ("ca sĩ", "hãng đĩa", "album") → loại ứng viên khác lớp. Không có từ kích hoạt thì giữ mọi lớp.
   - *Đặc trưng mềm* (cộng điểm ở bước 5, không loại): ngữ cảnh khớp thuộc tính/quan hệ ontology. "ca sĩ Việt Nam" → cộng điểm ứng viên có `area` thuộc Việt Nam (qua `area_ancestor`); "bài hát *của* X" → cộng điểm nếu X có quan hệ `trinh_bay` **hoặc** `sang_tac` (không loại nhạc sĩ chỉ sáng tác mà không có bản thu).
5. **Xếp hạng**: điểm tổng hợp tuyến tính hoặc logistic regression (tinh chỉnh trên **tập dev EL riêng**, §6.3) trên các đặc trưng: độ tương đồng chuỗi (có dấu/không dấu), cosine embedding, nguồn tên (primary name > alias > wikidata_vi), khớp kiểu, khớp ngữ cảnh, độ phổ biến (`log1p` số bản thu/phát hành, từ `idx.artist_stats`). **NIL** nếu điểm < ngưỡng; **mơ hồ** nếu khoảng cách top-1 và top-2 < δ → web app hỏi lại người dùng, harness lấy top-1 và ghi cờ `ambiguous`.

### 4.2 Đầu ra cho Text-to-SQL

```text
# Thực thể đã liên kết
- "Sơn Tùng" → NgheSi, artist.id = 123456 (tên trong CSDL: "Sơn Tùng M‐TP", Việt Nam, cá nhân)
- "Châu Kiệt Luân" → NgheSi, artist.id = 78910 (tên trong CSDL: "周杰倫", bí danh: "Jay Chou")
Dùng điều kiện theo id ở trên thay vì so khớp tên.
```

Cấp **id** thay vì tên giải quyết cùng lúc ba vấn đề: biến thể dấu, ký tự đặc biệt, và trùng tên. Nhưng không phải lớp nào cũng nên ép cứng theo id:

| Lớp của mention | Chính sách |
|---|---|
| `NgheSi`, `HangDia`, `KhuVuc`/`QuocGia`, `NgonNgu`, `TacPham` | Ép theo `id` |
| `Album` (release_group) | Ép theo `release_group.id`; không ép theo `release.id` (một album có nhiều phiên bản phát hành) |
| `BanThu` (recording) | **Không** ép một `recording.id`: một ca khúc (ví dụ "Diễm Xưa") có hàng chục bản thu. Nếu mention khớp một `work` → cấp `work.id` kèm gợi ý "các bản thu của tác phẩm này" (qua `l_recording_work`); nếu không → cấp tên chuẩn để lọc theo tên |

### 4.3 Ablation cho EL
- Có/không bí danh tiếng Việt từ Wikidata.
- Có/không ràng buộc kiểu từ ontology.
- Từng kênh sinh ứng viên (exact, FTS, fuzzy, embedding) bật/tắt.

---

## 5. Text-to-SQL với 4 cấu hình

### 5.1 Khung chung

```mermaid
sequenceDiagram
  participant U as Câu hỏi
  participant S as SchemaStrategy (C1..C4)
  participant P as PromptBuilder
  participant L as LLM
  participant X as Executor
  U->>S: question
  S-->>P: SchemaContext {ddl, descriptions, join_hints?, entities?, trace}
  P->>L: system + context + question (+ few-shot cố định)
  L-->>X: SQL
  X->>X: guard (sqlglot: chỉ SELECT, thêm LIMIT, timeout)
  alt lỗi cú pháp / lỗi thực thi (không áp dụng khi chỉ trả 0 dòng)
    X->>L: SQL + thông báo lỗi (1 vòng sửa)
    L-->>X: SQL'
  end
  X-->>U: rows + trace
```

```python
class SchemaStrategy(Protocol):
    name: str
    def build_context(self, question: str, *, entities: list[LinkedEntity] | None) -> SchemaContext: ...
```

Mọi cấu hình dùng chung `PromptBuilder`, few-shot (3 ví dụ cố định không thuộc benchmark), `Executor`, vòng tự sửa — chỉ `SchemaContext` khác nhau.

Vòng tự sửa chỉ chạy khi SQL lỗi; **không** chạy khi kết quả rỗng, vì benchmark quy ước gold luôn khác rỗng nên tự sửa khi rỗng là lợi dụng quy ước. Log cả `sql_initial` và `sql_final` để tính EX@initial và EX@final. Prompt yêu cầu chỉ `SELECT` các cột câu hỏi cần.

### 5.2 C1 — Toàn bộ schema
DDL đầy đủ các bảng + chú thích FK + mô tả tiếng Việt từng bảng/cột (dạng comment) + khối giá trị chuẩn của bảng tra cứu (§5.6). Là baseline và cũng là "cận trên về độ bao phủ" (recall schema = 100%), nhưng nhiễu cao, prompt dài.

### 5.3 C2 — Schema linking bằng truy xuất (phỏng theo LinkAlign)
Điều chỉnh pipeline truy xuất schema nhiều vòng của LinkAlign cho bối cảnh **một CSDL**:
1. **Viết lại truy vấn**: LLM tách câu hỏi thành các nhu cầu thông tin con (thực thể, thuộc tính, điều kiện), sinh từ khóa tiếng Anh tương ứng.
2. **Truy xuất vòng 1**: tìm top-k bảng và cột trong chỉ mục schema (embedding + BM25, hợp nhất bằng RRF).
3. **Truy xuất bổ sung**: LLM xem tập schema hiện có, chỉ ra thông tin còn thiếu → truy xuất thêm (tối đa 2 vòng).
4. **Lọc**: LLM loại bảng/cột không liên quan.
5. Xuất DDL của tập đã chọn **chỉ kèm các FK giữa chúng** — *không* thêm bảng cầu nối tự động. Đây là điểm khác biệt có chủ đích với C3: retrieval dễ bỏ sót bảng trung gian (`artist_credit_name`, `link`, `link_type`) vì chúng không mang ngữ nghĩa trực tiếp với câu hỏi.

### 5.4 C3 — Dẫn đường join bằng ontology (phỏng theo SchemaGraphSQL)
SchemaGraphSQL cho LLM chọn bảng nguồn/đích rồi tìm đường trên đồ thị FK. Ở đây thay đồ thị FK bằng **đồ thị ontology**:
1. LLM nhận **danh mục khái niệm** gọn (lớp + quan hệ + mô tả tiếng Việt, không có tên bảng) và trả một `ConceptQuery` (§3.4): các **biến có kiểu** và các cạnh `(biến nguồn, quan hệ, biến đích)`. Ví dụ "Khánh Ly thu âm những tác phẩm nào của Trịnh Công Sơn?" → `a: NgheSi`, `b: NgheSi`, `r: BanThu`, `w: TacPham`; `a -trinh_bay-> r`, `r -la_ban_thu_cua-> w`, `b -sang_tac-> w`.
2. `OntologyService.connect()` bung các cạnh đã có quan hệ và tìm đường/cây Steiner cho phần còn thiếu, lấy k = 1 (mặc định) hoặc k = 3 phương án nếu có nhiều quan hệ ứng viên.
3. Ngữ cảnh = DDL của các bảng trên đường + **bảng tên của mọi lớp có trong plan** (lấy từ `name_sources`, ví dụ `artist_alias` và `ext.artist_alias_vi` khi có `NgheSi`; `area_alias` khi có `KhuVuc`) + mô tả + **gợi ý join tường minh**. Bảng tên luôn được kèm để C3 không thua C1/C2 ở câu có bí danh/tên Hán-Việt chỉ vì thiếu bảng.

```text
# Đường join gợi ý (ontology)
a:NgheSi -[sang_tac]-> w:TacPham -[viet_bang]-> g:NgonNgu
  artist AS a
  JOIN l_artist_work AS law_1 ON law_1.entity0 = a.id
  JOIN link AS lk_1 ON lk_1.id = law_1.link
  JOIN link_type AS lt_1 ON lt_1.id = lk_1.link_type AND lt_1.name = 'composer'
  JOIN work AS w ON w.id = law_1.entity1
  JOIN work_language AS wl_1 ON wl_1.work = w.id
  JOIN language AS g ON g.id = wl_1.language
```

Biến thể thử thêm: so sánh với SchemaGraphSQL "nguyên bản" (đường ngắn nhất trên **đồ thị FK** thô) để tách đóng góp của *ngữ nghĩa quan hệ* khỏi đóng góp của *tìm đường* nói chung (C3-FK).

### 5.5 C4 — Ontology + liên kết thực thể
- Chạy EL trước; mỗi thực thể đã liên kết thành một **biến cố định** (lớp + `entity_id`) trong `ConceptQuery`, LLM chỉ cần nối các biến còn lại. Giảm phụ thuộc vào việc LLM đoán khái niệm.
- Ngữ cảnh = ngữ cảnh C3 + khối "Thực thể đã liên kết" (§4.2).
- Ablation cần có để tách hiệu ứng: **C1 + EL** và **C2 + EL** (EL độc lập với ontology đường join), để biết C4 tốt hơn C3 là do EL hay do tương tác.

### 5.6 Công bằng giữa các cấu hình
- Mô tả tiếng Việt của cột/bảng được cấp cho C1–C4 (C2 cũng index chúng). Nếu không, C2 truy xuất tiếng Việt trên tên cột tiếng Anh sẽ thua vì lý do ngoài đề tài. Có thể thêm ablation **C1 không mô tả** để đo riêng giá trị của mô tả.
- **Giá trị chuẩn của bảng tra cứu** (`artist_type`, `gender`, `release_group_primary_type`/`secondary_type`, `release_status`, các `link_type.name` chính như `composer`, `lyricist`, `member of band`, `performance`) được cấp cho **cả C1–C4**, kèm trong mô tả bảng. C3 không được lợi thế vì biết sẵn hằng số `'composer'` hay `'Group'`; C1/C2 không thua vì đoán `'songwriter'`, `'Band'`.
- **Quyền thấy `ext.artist_alias_vi`**: bảng này có trong schema của **mọi** cấu hình (mô tả: "bí danh tiếng Việt của nghệ sĩ, lấy từ Wikidata"), để C1–C3 vẫn có cơ hội trả lời câu có tên Hán-Việt. EX báo cáo **tách riêng** nhóm câu có thẻ `han_viet` / tên không có trong tên gốc MusicBrainz. Các bảng staging `ext.wd_*` không đưa vào (§2.1).
- **EL dùng mô hình cố định** (§4.1), giống nhau giữa các mô hình sinh SQL.
- Cùng ngân sách: tối đa 1 vòng tự sửa; ghi nhận số lời gọi LLM và token mỗi cấu hình (C2 và C3 tốn thêm lời gọi so với C1 — phải báo cáo trong cột độ trễ/chi phí).
- Cùng few-shot, cùng temperature 0, cùng giới hạn token đầu ra.

### 5.7 Mô hình
- **API**: 1 mô hình mạnh + 1 mô hình rẻ/nhanh (ví dụ một mô hình Claude Sonnet và một mô hình Haiku, hoặc tương đương của nhà cung cấp khác).
- **Mã nguồn mở**: 1 mô hình code cỡ 7–8B và 1 cỡ ~30B (ví dụ họ Qwen-Coder), phục vụ qua vLLM hoặc Ollama với endpoint OpenAI-compatible.
- Chốt phiên bản cụ thể lúc bắt đầu thực nghiệm và ghi vào `configs/models.yaml`; không đổi giữa chừng.
- **Ước lượng ngân sách trước**: 4 mô hình × 7 chiến lược × ~120 câu test ≈ 3.360 lượt chạy, tương đương khoảng 8.000–12.000 lời gọi LLM vì C2/C3/C4 gọi nhiều vòng. Chạy trên dev trước để đo token thực tế rồi mới nhân lên.

---

## 6. Benchmark

### 6.1 Lược đồ một mẫu

```json
{
  "id": "q087",
  "question": "Những tác phẩm nào do Trịnh Công Sơn sáng tác được viết bằng tiếng Việt?",
  "gold_sql": "SELECT DISTINCT w.name FROM artist a JOIN l_artist_work law ON ...",
  "ordered": false,
  "hop_bucket": "4+",
  "physical_joins": 6,
  "ontology_hops": 2,
  "ontology_path": ["NgheSi-sang_tac->TacPham", "TacPham-viet_bang->NgonNgu"],
  "gold_tables": ["artist", "l_artist_work", "link", "link_type", "work", "work_language", "language"],
  "gold_columns": ["artist.id", "l_artist_work.entity0", "..."],
  "entities": [{"mention": "Trịnh Công Sơn", "class": "NgheSi", "id": 0, "gid": "..."}],
  "tags": ["entity", "link_table", "diacritics"],
  "split": "test"
}
```

### 6.2 Phân tầng & phân bổ

Phân tầng theo **số join vật lý** trong SQL chuẩn như proposal (≤1, 2–3, ≥4), mỗi tầng ~50 câu; đồng thời lưu **số bước ontology** để phân tích chéo — vì một quan hệ ontology có thể ứng với 2–4 join (ví dụ `sang_tac` = 4 join), đây là điểm phân tích thú vị: lỗi tăng theo join vật lý hay theo bước ngữ nghĩa?

Thẻ phụ (đảm bảo mỗi tầng đều có): có thực thể tên riêng (≥60%), tên viết không dấu, tên trùng (homonym), tên Hán-Việt/phiên âm, gộp nhóm/đếm, sắp xếp + LIMIT, phủ định/NOT EXISTS, lớp con (album, nhóm nhạc, quốc gia).

### 6.3 Quy trình xây dựng
1. Liệt kê các mẫu đường trên ontology (1–4 bước) → viết **SQL mẫu có tham số** cho mỗi đường.
2. Điền tham số bằng thực thể thật (ưu tiên những thực thể có biến thể tên khó: trùng tên, có bí danh tiếng Việt).
3. LLM soạn nháp câu hỏi tiếng Việt từ SQL; **người** viết lại cho tự nhiên và kiểm tra nghĩa khớp SQL. Thêm ~30% câu viết tay hoàn toàn để tránh "giọng template".
4. Kiểm tra tự động: SQL chạy được, kết quả khác rỗng, có `ORDER BY` nếu có `LIMIT`, kết quả tất định (chạy 2 lần cùng hash), `gold_tables/columns` trích bằng `sqlglot` khớp với khai báo, và `physical_joins` khớp số join đếm từ SQL. Với `ORDER BY ... LIMIT k`: **không được hòa hạng ở biên** (giá trị ở vị trí k khác vị trí k+1), nếu hòa thì viết lại câu hỏi hoặc tăng/giảm k. Gold chỉ `SELECT` các cột câu hỏi hỏi. Gold trả **< 1000 dòng** (harness dùng chung guard `LIMIT 1000` với web app; nhờ vậy một dự đoán bị cắt ở 1000 dòng không bao giờ khớp nhầm).
5. Hai người gán nhãn độc lập cho ~20% mẫu để đo đồng thuận (nếu có điều kiện).
6. Chia **dev ~30 / test ~120**, phân tầng đều; mọi tinh chỉnh (prompt, k) chỉ dùng dev.
7. **Tập dev EL riêng** (~200–300 mention): 30 câu dev quá ít để chỉnh trọng số xếp hạng và ngưỡng NIL/δ. Mention lấy từ câu hỏi bổ sung không thuộc benchmark và từ biến thể tên sinh có kiểm soát (bỏ dấu, tên Hán-Việt, bí danh, lỗi chính tả), có tỷ lệ NIL ~15%. Tập thực thể của dev EL **không giao** với tập thực thể xuất hiện trong test Text-to-SQL (`check.py` kiểm tra theo `entity_id`).

---

## 7. Khung thực nghiệm & đánh giá

### 7.1 Harness

```text
configs/experiment.yaml
  models:     [api_strong, api_fast, oss_7b, oss_32b]
  strategies: [C1, C2, C3, C3-FK, C4, C1+EL, C2+EL]
  split:      test
  seeds:      [0]          # temperature 0; thêm seed nếu dùng sampling
```

- `run.py` chạy lưới, song song có giới hạn (rate limit API), **cache** phản hồi LLM theo `sha256(model, prompt, params)` → chạy lại miễn phí, tái lập được.
- Mỗi lần chạy ghi một dòng JSONL: `question_id, model, strategy, schema_context, selected_tables, join_plan, entities, prompt_tokens, completion_tokens, sql_initial, sql_final, exec_error, rows_hash, latency_by_stage`.
- `score.py` đọc JSONL → bảng metric; `analysis.ipynb` vẽ biểu đồ.

### 7.2 Metric

| Nhóm | Metric | Cách tính |
|---|---|---|
| Text-to-SQL | **Execution Accuracy (EX)**, báo cáo EX@initial và EX@final | So sánh multiset dòng kết quả (bỏ qua thứ tự nếu gold không `ORDER BY`), chuẩn hóa số (sai số 1e-6) và chuỗi; timeout 30s = sai. **Số cột phải bằng gold** (cột thừa, ví dụ `SELECT *`, là sai). Thứ tự cột, 2 bước: (1) gom cột theo *chữ ký* = multiset giá trị của cột, chỉ cho phép hoán vị π giữa các cột cùng chữ ký (O(m²)); (2) với mỗi π (tối đa 120), **so multiset các dòng** (hoặc danh sách dòng nếu `ordered`) — đúng nếu có một π khớp. Bước 2 là bắt buộc: gold `[(A,1),(B,2)]` và dự đoán `[(A,2),(B,1)]` cùng chữ ký từng cột nhưng sai |
| Schema linking | Table P/R/F1, Column P/R/F1, Context recall / precision, tỷ lệ nén token (bảng tên `artist_alias`, `ext.artist_alias_vi`, `area_alias`, `label_alias` không tính vào P/R/F1, vì cấu hình không có EL phải dùng chúng để tra tên còn gold dùng `id`; tỷ lệ dùng bảng tên báo cáo riêng) | Trích bảng/cột từ SQL dự đoán bằng `sqlglot`, so với gold. **Context recall**: ngữ cảnh schema đưa vào prompt có chứa đủ bảng gold không (đo trần của C2/C3). **Context precision**: tỷ lệ bảng trong ngữ cảnh thực sự thuộc gold. **Tỷ lệ nén**: token ngữ cảnh so với C1 |
| Đường join | Join-edge F1, Exact path match | Trích tập cạnh join `(bảng.cột = bảng.cột)` + điều kiện `link_type.name`; so tập cạnh với gold; exact match = trùng hoàn toàn. Cạnh nối tới bảng tên bị loại như ở dòng trên |
| EL | Mention P/R/F1, Accuracy@1, Recall@k ứng viên, NIL accuracy | Theo `entities` trong gold |
| Hiệu năng | Độ trễ p50/p95 theo từng giai đoạn, số lời gọi LLM, token, chi phí ước tính | Đo trong harness |

### 7.3 Phân tích
- EX theo tầng join × cấu hình × mô hình (biểu đồ cột nhóm).
- **Ma trận lỗi** gán nhãn bán tự động: sai bảng, thiếu bảng cầu nối, sai điều kiện join, sai `link_type`, sai thực thể, sai lọc giá trị, sai gộp nhóm, lỗi cú pháp. Quy tắc tự động từ so sánh tập bảng/cạnh/thực thể; phần còn lại gán tay.
- **Ý nghĩa thống kê**: ~120 câu test (~40 câu/tầng) không đủ để so mọi cặp (7 chiến lược = 21 cặp mỗi mô hình). **Chốt trước 5 giả thuyết chính**: C3 vs C1, C3 vs C2, C3 vs C3-FK, C4 vs C3, C4 vs C1+EL. Kiểm định bằng **McNemar** với hiệu chỉnh **Holm–Bonferroni**, kèm khoảng tin cậy bootstrap 95% cho EX. Các so sánh khác chỉ mang tính mô tả.

---

## 8. Ứng dụng web

### 8.1 Kiến trúc

```mermaid
flowchart LR
  FE[React + Cytoscape.js] -- REST/SSE --> API[FastAPI]
  API --> PIPE[Pipeline dùng chung với harness]
  PIPE --> DB[(DuckDB read-only)]
  PIPE --> LLM[LLM API / vLLM]
```

### 8.2 Endpoint

| Endpoint | Mô tả |
|---|---|
| `POST /ask` | `{question, strategy, model}` → stream từng giai đoạn qua SSE: thực thể → kế hoạch join → SQL → kết quả |
| `POST /disambiguate` | Người dùng chọn ứng viên khi EL mơ hồ; chạy lại từ bước `SchemaStrategy` với `resolved_entities` cố định (đổi thực thể có thể đổi lớp, nên đường join ontology cũng phải tính lại) |
| `POST /sql/run` | Chạy SQL người dùng sửa tay (qua cùng guard) |
| `GET /ontology` | Đồ thị ontology (nút, cạnh, mô tả) để vẽ |
| `GET /entity/{class}/{id}` | Thẻ thông tin thực thể |

### 8.3 Giao diện
- Ô câu hỏi + chọn cấu hình/mô hình; tùy chọn **so sánh song song 2 cấu hình**.
- Panel **Thực thể**: mention được tô màu trong câu hỏi; mỗi mention hiện top-k ứng viên kèm điểm, nút chọn lại.
- Panel **Ontology**: toàn đồ thị mờ, đường/cây được chọn tô sáng; click cạnh xem đường join vật lý.
- Panel **SQL**: có highlight, sửa và chạy lại.
- Bảng kết quả (phân trang) + dải thời gian từng giai đoạn.

### 8.4 An toàn thực thi
Danh sách hàm bị chặn (denylist) không đủ với DuckDB: *replacement scan* (`SELECT * FROM '/etc/passwd'`) và các hàm `read_json`, `read_text`, `glob`, `getenv`… vẫn lọt. Vì vậy chặn ở **cấu hình DuckDB**, còn `sqlglot` chỉ là lớp thứ hai:

1. Mở `duckdb.connect('mb.duckdb', read_only=True)`; nạp sẵn các extension cần (`fts`, `vss`) **trước** bước 2.
2. `SET enable_external_access = false; SET memory_limit = '4GB'; SET threads = 4; SET lock_configuration = true;` — đã thử với DuckDB 2.0.1: đọc file qua replacement scan và `getenv` đều bị chặn, và không `SET` lại được sau khi khóa. `memory_limit` chặn truy vấn kiểu `CROSS JOIN` lỗi làm hết RAM trước khi hết timeout.
3. Mỗi request dùng `conn.cursor()` riêng (kết nối Python của DuckDB không thread-safe).
4. `sqlglot` parse, chỉ chấp nhận một câu `SELECT`/`WITH`; tự thêm `LIMIT 1000`.
5. Timeout 30s qua `cursor.interrupt()` từ luồng giám sát. Đã thử với DuckDB 2.0.1: hai cursor của cùng một kết nối chạy song song, `interrupt()` trên cursor chậm chỉ hủy truy vấn đó, cursor còn lại vẫn trả kết quả bình thường. Giữ một unit test cho hành vi này.

**Phạm vi**: bản **Streamlit** (gọi cùng pipeline, đồ thị bằng `streamlit-agraph`) thuộc phần core và đủ để demo. Bản FastAPI + React + Cytoscape.js ở trên là phần mở rộng, chỉ làm sau khi đã khóa số liệu thực nghiệm (§11).

---

## 9. Mở rộng: Phân giải thực thể nghệ sĩ Wikidata ↔ MusicBrainz

### 9.1 Bài toán
- **Đầu vào**: tập bản ghi nghệ sĩ Wikidata *W* và toàn bộ nghệ sĩ MusicBrainz *M*.
- **Đầu ra**: với mỗi item `w ∈ W`, hoặc một nghệ sĩ `m ∈ M` khớp với nó, hoặc **NIL** (không có trong MB). Ràng buộc 1–1: mỗi `m` khớp tối đa một `w`.
- **Mục đích**: (1) so sánh luật / embedding / học máy, có và không có đặc trưng ontology; (2) sinh bí danh tiếng Việt mới cho nghệ sĩ mà Wikidata chưa gắn P434.

### 9.2 Dữ liệu và đáp án

**Hai nhóm item Wikidata**

| Nhóm | Định nghĩa | Dùng để |
|---|---|---|
| *Có nhãn* (L) | item nghệ sĩ có `P434` | train / dev / test, đáp án từ P434 |
| *Chưa nhãn* (U) | item nghệ sĩ có nhãn `vi`, **không** có `P434` | bổ sung bí danh (§9.8), không có đáp án tự động |

Item nghệ sĩ: `P31 = Q5` và `P106` thuộc nhóm nghề âm nhạc (ca sĩ, nhạc sĩ, nhạc công…), hoặc `P31` thuộc nhóm nhạc/dàn nhạc/hợp xướng (Q215380 và các lớp con).

Không dùng `P279*` trực tiếp trong truy vấn lớn trên WDQS (dễ quá 60s timeout). Làm hai bước: (1) truy vấn nhỏ lấy danh sách QID nghề âm nhạc và lớp nhóm nhạc, lưu thành file; (2) truy vấn item bằng `VALUES` trên danh sách đó, phân trang. Phương án dự phòng: QLever (endpoint Wikidata) hoặc trích từ JSON dump.

Ngoài nhãn `vi`, lấy thêm nhãn và bí danh `en` cùng ngôn ngữ gốc (`zh`, `ja`, `ko`…). Đây là cầu nối duy nhất cho các cặp kiểu *Châu Kiệt Luân* ↔ `周杰倫`, vì tên Hán-Việt và tên gốc không giống nhau về mặt chuỗi.

**Làm sạch đáp án P434**

| Tình huống | Xử lý |
|---|---|
| MBID trỏ tới nghệ sĩ đã bị gộp | Tra `artist_gid_redirect` (thêm bảng này vào ETL) để lấy nghệ sĩ hiện hành |
| MBID không còn tồn tại | Bỏ cặp |
| Một item có nhiều P434, sau khi tra redirect vẫn ra nhiều nghệ sĩ | Gắn cờ `multi_gold`, loại khỏi test 1–1, chấp nhận bất kỳ MBID nào khi phân tích |
| Nhiều item cùng trỏ tới một MBID (item trùng trên Wikidata) | Gắn cờ `dup_item`, loại khỏi test |
| P434 sai | Kiểm tra thủ công ngẫu nhiên 100 cặp, báo cáo tỷ lệ sai làm sai số nền của đáp án |

**Chống rò rỉ đáp án**
- Không dùng P434 làm đặc trưng.
- Phía MB chỉ dùng tên và bí danh gốc của MusicBrainz. Không dùng `ext.artist_alias_vi`, vì bảng này sinh ra từ chính P434.
- Không dùng quan hệ URL Wikidata trong MusicBrainz (`l_artist_url`); bảng này không nằm trong danh sách bảng đã chọn.
- **Đặc trưng thống kê không phụ thuộc cách cắt dữ liệu**: `popularity_mb` lấy từ `idx.artist_stats` (tính trên dump gốc), `member_overlap` dùng `l_artist_artist` đầy đủ (§2.2). Nếu không, cặp dương (nghệ sĩ có P434, nằm trong tập hạt giống) luôn có bản thu còn ứng viên âm thì không, mô hình sẽ học quy luật giả "có bản thu ⇒ khớp". Kiểm tra: so phân phối `popularity_mb` của ứng viên âm giữa L và U.

**Chia tập và phân tầng**
- Chia L theo QID thành train 60% / dev 20% / test 20%.
- Phân tầng test theo bốn trục, để báo cáo F1 theo từng tầng:
  1. *Độ mơ hồ*: số nghệ sĩ MB có cùng khóa tên chuẩn hóa (1, 2–5, >5).
  2. *Độ nổi tiếng*: số bản thu trong MB (0, ít, nhiều).
  3. *Độ đầy đủ thông tin*: số thuộc tính so sánh được ở cả hai phía (năm, quốc gia, giới tính, thành viên).
  4. *Chữ viết*: tên MB là chữ Latin hay không; nhãn `vi` có trùng tên MB sau chuẩn hóa hay không.
- **Mô phỏng NIL**: với 20% item test, xóa nghệ sĩ đáp án khỏi *M* khi chạy — xóa khỏi **mọi** chỉ mục blocking (khóa tên, LSH, ANN), không chỉ khỏi bảng. Hệ thống đúng nếu trả NIL. Nhờ vậy đo được khả năng "biết khi nào không khớp", điều mà nhóm U đòi hỏi.
- **Khi chạy trên U**: so khớp trên **toàn bộ** *M*, không loại trước các nghệ sĩ đã có P434. Nếu loại trước, một item trong U thực chất là item trùng của nghệ sĩ đã có P434 sẽ mất đích thật và có thể khớp nhầm sang nghệ sĩ trùng tên. Hậu xử lý: cặp rơi vào MBID đã có P434 hợp lệ được gắn cờ `possible_dup_item` (ứng viên item trùng trên Wikidata), không tự động sinh bí danh, và được thống kê riêng.

### 9.3 Bản ghi chuẩn hóa

Hai nguồn được đưa về cùng một dạng bản ghi; ánh xạ thuộc tính lấy từ ontology:

```python
class ArtistRecord(BaseModel):
    source: Literal["wd", "mb"]
    id: str                          # QID hoặc artist.id
    names: list[Name]                # text, norm, ascii, lang, kind (label/alias/sort_name)
    kind: Literal["person", "group", "orchestra", "choir", "other"] | None
    gender: str | None
    begin_year: int | None           # năm sinh hoặc năm thành lập
    end_year: int | None
    countries: set[str]              # mã ISO 3166-1 alpha-2, hoặc ISO 3166-3 cho quốc gia cũ
    related_names: set[str]          # thành viên / nhóm đã tham gia, đã chuẩn hóa
    popularity: float                # log1p(số bản thu) hoặc log1p(số sitelink)
```

| Thuộc tính | Wikidata | MusicBrainz (qua ontology) |
|---|---|---|
| `kind` | `P31` (Q5 → person, Q215380 → group…) | `artist.type` → `artist_type.name` |
| `gender` | `P21` | `artist.gender` → `gender.name` |
| `begin_year` | `P569` (người), `P571` (nhóm); chỉ lấy khi độ chính xác ≥ năm | `artist.begin_date_year` |
| `countries` | `P27` (người), `P495`/`P740` (nhóm) → quốc gia → `P297` (mã ISO) | `artist.area`, `artist.begin_area` → `area_ancestor` → quốc gia → `iso_3166_1` |
| `related_names` | `P463` (thành viên của), `P527` (gồm có) | `l_artist_artist` với `link_type.name = 'member of band'` |

Hai phía nối quốc gia qua **mã ISO 3166-1** chứ không qua tên, nên tránh được khác biệt ngôn ngữ. Quốc gia cũ không có `P297` (Liên Xô, Nam Tư, Tiệp Khắc…) dùng mã ISO 3166-3 (`P773` ↔ bảng `iso_3166_3` của MusicBrainz); không có cả hai thì coi là thiếu.

### 9.4 Blocking

Mỗi `w` lấy ứng viên từ hợp của ba bộ sinh khóa, áp lên **mọi** tên của `w` (vi, en, ngôn ngữ gốc, bí danh):

1. **Khóa tên**: `name_ascii`, và `name_ascii` có token sắp xếp (bắt đảo họ/tên).
2. **MinHash LSH** trên 3-gram ký tự: bắt lỗi chính tả, biến thể phiên âm.
3. **ANN embedding** top-k (k = 20) trên tên, bằng mô hình đa ngữ: bắt khác chữ viết.

**Chi phí ANN**: ~2,5 triệu nghệ sĩ + bí danh ≈ 4 triệu chuỗi; với BGE-M3 (1024 chiều, float32) là ≈ 16 GB vector. Dùng mô hình 384 chiều, lưu float16, chỉ mục FAISS IVF-PQ. Trên thực tế, khóa tên + LSH áp lên nhãn `en` và nhãn ngôn ngữ gốc đã gánh phần lớn recall; ANN chủ yếu cho phần còn lại — đo đóng góp riêng của ANN để quyết định có giữ không.

**Khóa quá phổ biến** (> 500 bản ghi MB, ví dụ tên một từ rất thông dụng): không đẩy sang ANN theo tên (500 bản ghi trùng tên có cosine như nhau, ANN không phân biệt được). Thay vào đó tinh khóa bằng `(name_ascii, kind)`, rồi `(name_ascii, quốc gia)`; vẫn quá lớn thì lấy top theo độ phổ biến và ghi nhận là giới hạn.

Đo trên dev: *pair completeness* (tỷ lệ cặp đúng có trong tập ứng viên, mục tiêu ≥ 0,98), *reduction ratio*, số ứng viên trung bình mỗi item. Báo cáo đóng góp của từng bộ sinh khóa (bật/tắt từng cái).

### 9.5 Đặc trưng

Mỗi đặc trưng so sánh trả về **giá trị + cờ thiếu**, vì thiếu thông tin ở một phía (rất phổ biến) phải khác với mâu thuẫn.

| Nhóm | Đặc trưng | Ghi chú |
|---|---|---|
| Cơ bản | `name_exact` | có cặp tên trùng sau chuẩn hóa (có dấu / không dấu) |
| Cơ bản | `name_jw_max`, `name_tokenset_max` | giá trị lớn nhất trên mọi cặp tên, kèm ngôn ngữ của cặp tốt nhất |
| Cơ bản | `emb_cos` | cosine embedding tên |
| Cơ bản | `block_ambiguity` | số ứng viên trong block có cùng khóa tên: giúp mô hình biết khi nào tên trùng là chưa đủ |
| Cơ bản | `popularity_mb`, `popularity_wd` | |
| Ontology | `kind_compat` | khớp / mâu thuẫn / thiếu, theo bảng ánh xạ loại trong ontology |
| Ontology | `gender_compat` | khớp / mâu thuẫn / thiếu |
| Ontology | `year_diff` | \|Δ năm\|; coi là khớp nếu ≤ 1 |
| Ontology | `country_overlap` | giao tập quốc gia khác rỗng / rỗng / thiếu |
| Ontology | `member_overlap` | Jaccard của `related_names` |

"Không ontology" = chỉ nhóm Cơ bản. "Có ontology" = cả hai nhóm.

### 9.6 Bộ so khớp

**Luật** (danh sách quyết định, chạy theo thứ tự):

| Luật | Không ontology | Có ontology |
|---|---|---|
| R1 | `name_exact` và là ứng viên duy nhất có tên trùng trong block → khớp | `name_exact` và **không có mâu thuẫn cứng** → khớp; nếu nhiều ứng viên thỏa, chọn ứng viên có nhiều thuộc tính khớp nhất |
| R2 | `name_jw_max ≥ 0,95` và duy nhất → khớp | `name_jw_max ≥ 0,90` và **≥ 2 thuộc tính khớp** → khớp |
| R3 | còn lại → NIL | còn lại → NIL |

Ngưỡng chọn trên dev, cố định trước khi chạy test.

**Mâu thuẫn cứng phải được kiểm chứng trước**: trên các cặp đúng của dev, đo tỷ lệ cặp có loại khác nhau, giới tính khác nhau, |Δ năm| ≥ 2, quốc gia rời nhau (thường gặp với nghệ sĩ định cư nước ngoài hoặc hai quốc tịch). Chỉ thuộc tính nào có tỷ lệ < 1% mới được dùng làm mâu thuẫn cứng; còn lại chuyển thành điều kiện mềm (trừ điểm), và ngưỡng năm nới theo phân phối quan sát được.

**Embedding**: chuyển bản ghi thành văn bản theo mẫu. Không ontology: chỉ ghép các tên. Có ontology: `"{tên}; {loại}; {quốc gia}; {năm}"`. Tính cosine, chọn ngưỡng τ tối đa F1 trên dev.

**Học máy**: LightGBM (xử lý giá trị thiếu tự nhiên, nhanh với dữ liệu dạng bảng ít cột), logistic regression làm đối chứng dễ diễn giải.
- Huấn luyện trên **chính các cặp do blocking sinh ra** ở tập train: mẫu âm là các ứng viên sai trong block, tức là đúng phân phối "khó" mà mô hình sẽ gặp. Cân bằng lớp bằng trọng số.
- Hiệu chỉnh xác suất (isotonic trên dev), để điểm dùng được làm độ tin cậy ở §9.8.
- Giải thích bằng độ quan trọng đặc trưng / SHAP.

**Gán 1–1 và NIL** (chung cho cả ba): lọc cặp dưới ngưỡng → gán tham lam theo điểm giảm dần (dùng Hungarian khi một nhóm ứng viên chồng chéo lớn hơn 2) → item không còn ứng viên là NIL.

### 9.7 Đánh giá

| Đo gì | Metric |
|---|---|
| Blocking | Pair completeness, reduction ratio, số ứng viên trung bình |
| So khớp | Precision / Recall / F1 trên cặp ở ngưỡng đã chốt; đường PR và AUC-PR |
| NIL | Accuracy trên các item mô phỏng NIL |
| Theo tầng | F1 theo độ mơ hồ, độ nổi tiếng, độ đầy đủ, chữ viết |
| Ablation | Bỏ từng đặc trưng ontology (leave-one-out) để biết đặc trưng nào đóng góp |
| Độ tin cậy | Bootstrap 95% CI cho F1; so sánh cặp cấu hình bằng bootstrap ghép cặp |

Bảng kết quả chính: {luật, embedding, ML} × {không ontology, có ontology}, cột P / R / F1 / NIL-acc.

Phân loại lỗi: trùng tên khác người, khác chữ viết không bắt được, thiếu thuộc tính, mâu thuẫn dữ liệu nguồn, đáp án P434 sai.

### 9.8 Bổ sung bí danh tiếng Việt

**Sinh bí danh**
1. Chạy cấu hình tốt nhất trên nhóm U, giữ cặp có xác suất đã hiệu chỉnh ≥ τ_cao. τ_cao chọn sao cho precision trên dev ≥ 0,95.
2. Nhãn và bí danh `vi` của item thành bí danh ứng viên. Bỏ các tên trùng tên/bí danh MB sau chuẩn hóa (không thêm thông tin).
3. Ghi vào `ext.artist_alias_vi_er(artist_id, alias, qid, score, method, run_id)`, có nguồn gốc đầy đủ.

**Kiểm định thủ công**: lấy mẫu 100 cặp, phân tầng theo khoảng điểm. Ước lượng precision kèm khoảng Wilson 95%. Chỉ đưa bí danh vào hệ thống EL nếu cận dưới ≥ 0,9.

**Đo tác động bằng mô phỏng** (có đáp án, khác với nhóm U):
1. Với các item test trong L, tạm xóa bí danh `vi` lấy qua P434 khỏi `ext.artist_alias_vi`.
2. Chạy ER và sinh bí danh như trên.
3. Đo *alias recall/precision* (khôi phục được bao nhiêu bí danh đã xóa), và Accuracy@1 của EL trên các câu benchmark nhắc tới nghệ sĩ này, với ba mức:
   (a) chỉ bí danh MB; (b) + bí danh qua P434; (c) + bí danh từ ER.

Mức (c) càng gần (b) thì ER càng thay thế được P434 cho những nghệ sĩ Wikidata chưa liên kết.

### 9.9 Bảng và module

| Bảng (schema `er`) | Nội dung |
|---|---|
| `wd_record`, `mb_record` | Bản ghi chuẩn hóa (§9.3) |
| `gold` | Cặp (qid, artist_id) đã làm sạch, cờ `multi_gold` / `dup_item`, `split` |
| `candidate` | Cặp ứng viên + bộ sinh khóa đã tạo ra |
| `feature` | Vector đặc trưng của từng cặp |
| `match` | Kết quả (qid, artist_id \| NULL, score, method, config, run_id) |

Module trong `er/`: `records.py`, `gold.py`, `blocking.py`, `features.py`, `matchers/` (`rules.py`, `embedding.py`, `ml.py`), `assign.py`, `evaluate.py`, `enrich.py`, `audit.py`.

---

## 10. Cấu trúc mã nguồn

```text
data-platform/
├── configs/              # models.yaml, experiment.yaml, app.yaml
├── data/                 # (gitignore) dump, parquet, mb.duckdb
├── ontology/
│   ├── musicbrainz.yaml  # nguồn sự thật
│   ├── fk.yaml           # FK từ CreateFKConstraints.sql
│   ├── schema.py         # Pydantic models cho YAML
│   ├── compiler.py       # → đồ thị, prompt, chỉ mục schema
│   ├── service.py        # OntologyService
│   └── validate.py
├── etl/
│   ├── load_musicbrainz.py
│   ├── slice.py
│   ├── build_area_ancestor.py
│   ├── build_artist_stats.py   # độ phổ biến từ dump gốc
│   ├── fetch_wikidata.py
│   └── build_name_index.py
├── el/                   # mention.py, normalize.py, candidates.py, rank.py
├── t2s/
│   ├── strategies/       # full.py, retrieval.py, ontology_path.py, ontology_el.py
│   ├── prompt.py
│   ├── llm.py            # client OpenAI-compatible + cache
│   ├── guard.py
│   └── executor.py
├── er/                   # records, gold, blocking, features, matchers/, assign, evaluate, enrich, audit
├── benchmark/
│   ├── questions.jsonl
│   ├── templates/
│   └── build.py, check.py
├── eval/                 # run.py, score.py, metrics/, analysis.ipynb
├── app/
│   ├── streamlit_app.py  # demo core
│   ├── api/              # FastAPI (mở rộng)
│   └── web/              # React + Cytoscape.js (mở rộng)
└── tests/
```

Thư viện chính: `duckdb`, `pydantic`, `pyyaml`, `networkx`, `sqlglot`, `rapidfuzz`, `sentence-transformers` (hoặc `FlagEmbedding`), `faiss-cpu` (nếu không dùng DuckDB VSS), `openai` (client chung), `fastapi`, `uvicorn`, `pandas`, `scikit-learn`, `lightgbm` (tùy chọn), `rdflib` (tùy chọn).

---

## 11. Lộ trình & rủi ro

### 11.1 Thứ tự triển khai (theo phụ thuộc)

| Giai đoạn | Đầu ra | Điều kiện xong |
|---|---|---|
| 1a. Dữ liệu | `mb.duckdb` + `ext.*` + `area_ancestor` | Validator FK pass, thống kê số dòng |
| 1b. Ontology | `musicbrainz.yaml` phủ toàn bộ bảng lõi | Validator ontology pass |
| 1c. Benchmark | 150 câu, dev/test | `check.py` pass, phân tầng cân bằng |
| 2. EL | Pipeline EL + báo cáo trên dev | Recall@10 ứng viên đạt mức chấp nhận được trên dev |
| 3. Text-to-SQL | 4 chiến lược + harness | Chạy end-to-end 1 mô hình trên dev |
| 4. Thực nghiệm | Bảng kết quả đầy đủ + phân tích lỗi | Đủ lưới mô hình × cấu hình trên test |
| 5a. Demo Streamlit | Demo core | Đi hết luồng hỏi → kết quả, hiện SQL, đường ontology, thực thể |
| 5b. Web React (mở rộng) | FastAPI + React + Cytoscape.js | Như 5a, thêm so sánh song song và sửa SQL |
| 6. ER (mở rộng) | P/R/F1 + bí danh mới + đánh giá lại EL | |

Khối lượng hiện tại tương đương hai đề tài, nên chia ranh giới cứng:
- **Core (bắt buộc xong trước)**: giai đoạn 1–4 + 5a.
- **Mở rộng (chỉ bắt đầu sau khi khóa số liệu core)**: 5b và 6.

### 11.2 Rủi ro & giảm thiểu

| Rủi ro | Giảm thiểu |
|---|---|
| Ít nghệ sĩ Việt trong MusicBrainz, dữ liệu thưa | Benchmark kết hợp nghệ sĩ quốc tế; khai thác nhóm Hán-Việt/phiên âm; kiểm tra độ phủ trước khi chốt câu hỏi |
| "Bài hát" mơ hồ (recording vs work), "album" (release vs release_group) | Hướng dẫn gán nhãn ghi rõ quy ước; ontology định nghĩa từ đồng nghĩa; ghi nhận trong phân tích lỗi |
| Cỡ benchmark nhỏ → khác biệt không có ý nghĩa thống kê | McNemar + bootstrap CI; báo cáo trung thực; có thể thêm paraphrase để tăng độ bền nhưng tính riêng |
| SPARQL Wikidata timeout | Tránh `P279*` trong truy vấn lớn (dùng `VALUES`), phân trang theo lô; dự phòng: QLever hoặc JSON dump |
| Chi phí/rate limit API | Ước lượng ngân sách trước (§5.7); cache theo hash prompt; chạy dev trước; dùng mô hình rẻ cho lặp prompt |
| Khối lượng vượt sức một đồ án | Ranh giới core / mở rộng ở §11.1 |
| Ontology "tự khớp" benchmark (thiên vị người xây) | Xây ontology **trước** khi viết câu hỏi test; ghi log mọi thay đổi ontology sau đó; nhóm câu viết tay không theo template |
| Mô hình mã nguồn mở không tuân thủ định dạng | Structured output / grammar-constrained decoding (vLLM hỗ trợ), trích SQL bằng regex dự phòng |

---

## 12. Các quyết định cần chốt sớm

Mỗi mục có phương án đề xuất; cần chốt trước khi bắt đầu giai đoạn 1.

| # | Quyết định | Đề xuất |
|---|---|---|
| 1 | Quy mô dữ liệu | Máy ≥ 16 GB RAM: **giữ toàn bộ** các bảng đã chọn. Nếu phải cắt: theo đúng phương án dự phòng ở §2.2 (giữ đủ `artist`, `work`, `l_artist_artist`; độ phổ biến tính từ dump gốc) |
| 2 | Quy ước "bài hát" / "album" / "đến từ" | "bài hát" = `recording`, trừ khi nói về sáng tác / lời / ngôn ngữ → `work`. "album" = `release_group` primary type Album, không loại Live/Compilation trừ khi câu hỏi nói rõ. "đến từ" = `artist.area` + `area_ancestor` với `depth >= 0` |
| 3 | Mô hình và ngân sách | 2 API + 2 mã nguồn mở; ước lượng chi phí cho ~3.360 lượt chạy test (~8.000–12.000 lời gọi LLM) và hạ tầng GPU cho mô hình mở |
| 4 | Ngữ cảnh cấp cho C1/C2 | Cấp đầy đủ mô tả tiếng Việt **và** giá trị chuẩn của bảng tra cứu cho cả C1–C4; thêm ablation C1 không mô tả |
