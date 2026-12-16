# Thiết kế hệ thống: Lớp Ontology cho Text-to-SQL và Liên kết thực thể trên MusicBrainz

> Tài liệu thiết kế cho đồ án. Phạm vi: dữ liệu → ontology → liên kết thực thể → Text-to-SQL (4 cấu hình) → khung thực nghiệm → web demo → mở rộng phân giải thực thể Wikidata ↔ MusicBrainz.

---

## 0. Mục tiêu thiết kế

| # | Mục tiêu | Hệ quả thiết kế |
|---|----------|-----------------|
| G1 | **Một nguồn sự thật** về ngữ nghĩa schema, dùng chung cho Text-to-SQL, liên kết thực thể (EL) và phân giải thực thể (ER) | Ontology viết bằng YAML, biên dịch thành đồ thị + prompt + chỉ mục tên; mọi module đọc qua `OntologyService` |
| G2 | **So sánh công bằng** giữa 4 cấu hình | Cùng LLM, cùng prompt khung, cùng bộ sinh SQL/tự sửa lỗi; chỉ thay khối "ngữ cảnh schema". Mô tả tiếng Việt cho cột/bảng được cấp cho *mọi* cấu hình (xem §5.6) |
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
| Data layer | CSDL MusicBrainz lát cắt + bảng mở rộng Wikidata | DuckDB (file `.duckdb`), Parquet làm định dạng trung gian |
| Ontology layer | Khái niệm, thuộc tính, quan hệ, đường join chuẩn, mô tả tiếng Việt, từ kích hoạt kiểu | YAML + Pydantic (schema), `networkx` (đồ thị), tùy chọn xuất OWL/Turtle bằng `rdflib` để minh họa |
| Entity linking | Phát hiện mention → sinh ứng viên → lọc kiểu → xếp hạng → NIL | DuckDB FTS (BM25), `rapidfuzz`, embedding đa ngữ (BGE-M3 / multilingual-e5), DuckDB VSS hoặc FAISS |
| Schema linking | 4 chiến lược cắm-rút được (Strategy pattern) | Python |
| SQL generation | Prompt builder + LLM client + guard + executor | Client OpenAI-compatible (dùng chung cho API và vLLM/Ollama), `sqlglot` |
| Evaluation | Chạy lưới cấu hình × mô hình × câu hỏi, tính metric, phân tích | Python, JSONL, pandas, notebook |
| Web app | Hỏi đáp + hiển thị SQL, kết quả, đường đi ontology, thực thể | FastAPI + React/Vite + Cytoscape.js (phương án nhanh: Streamlit) |

---

## 2. Tầng dữ liệu

### 2.1 Chọn bảng (~30 bảng lõi)

| Nhóm | Bảng | Ghi chú cho LLM / ontology |
|---|---|---|
| Nghệ sĩ | `artist`, `artist_type`, `gender`, `artist_alias`, `artist_gid_redirect` | `artist.type` → Person/Group/Orchestra/Choir…; ngày tháng tách `begin_date_year/month/day` |
| Ghi danh nghệ sĩ | `artist_credit`, `artist_credit_name` | **Bẫy lớn**: recording/release/release_group/track không trỏ thẳng tới `artist` mà qua `artist_credit` |
| Khu vực | `area`, `area_type`, `iso_3166_1`, `country_area`, `l_area_area`, `area_ancestor`* | Phân cấp thành phố → tỉnh → quốc gia |
| Hãng đĩa | `label`, `label_type`, `label_alias` | |
| Phát hành | `release_group`, `release_group_primary_type`, `release`, `release_status`, `release_country`, `release_label`, `medium`, `medium_format`, `track` | "album" ≈ `release_group` có primary type = Album, **không** phải `release` |
| Bản thu | `recording` | "bài hát" trong câu hỏi có thể là recording hoặc work |
| Tác phẩm | `work`, `work_type`, `work_language`, `language` | Ngôn ngữ của tác phẩm nằm ở bảng nối `work_language` (một tác phẩm có thể nhiều ngôn ngữ) |
| Quan hệ | `link`, `link_type`, `l_artist_artist`, `l_artist_work`, `l_recording_work` | **Bẫy lớn**: cột `entity0/entity1` + lọc `link_type.name` (`member of band`, `composer`, `lyricist`, `performance`…) |

\* `area_ancestor(area, ancestor, depth)` là bảng **dẫn xuất** (bao đóng bắc cầu của quan hệ `part of` trong `l_area_area`), materialize một lần lúc ETL. Nó nằm trong schema mà **mọi** cấu hình đều thấy, để câu hỏi kiểu "nghệ sĩ đến từ Việt Nam" không phụ thuộc vào việc LLM tự viết đệ quy.

Những bẫy trên chính là thứ ontology cần "che": mỗi bẫy là một quan hệ ngữ nghĩa ngắn (1 cạnh ontology) nhưng cần 2–4 join vật lý.

### 2.2 Cắt lát dữ liệu

Không cắt bảng nghệ sĩ/bí danh (EL cần **toàn bộ không gian tên** mới có hiện tượng trùng tên thật), chỉ cắt khối phát hành/bản thu vốn rất lớn:

1. **Giữ đầy đủ**: `artist`, `artist_alias`, `area*`, `label*`, `work`, các bảng tra cứu, `link_type`.
2. **Tập nghệ sĩ hạt giống** S = nghệ sĩ có liên kết Wikidata (qua P434) ∪ nghệ sĩ có khu vực thuộc Việt Nam ∪ mẫu ngẫu nhiên có phân tầng theo số lượng phát hành.
3. **Giữ** `release_group/release/medium/track/recording` có `artist_credit` chứa nghệ sĩ trong S, cùng các bảng `l_*` và `work` liên quan.
4. Kiểm tra toàn vẹn tham chiếu sau khi cắt (script `validate_fk.py`): mọi FK còn trỏ được, nếu không thì loại dòng con.

Có thể giữ cả bản đầy đủ (DuckDB xử lý được hàng chục triệu dòng trên laptop) để đo độ trễ ở quy mô thật; benchmark chạy trên **một snapshot cố định** (ghi rõ ngày dump và hash file).

### 2.3 ETL

- Nguồn: bản dump PostgreSQL của MusicBrainz (`mbdump.tar.bz2`, file TSV không header, `\N` là NULL). Lấy định nghĩa cột từ `CreateTables.sql` trong repo `musicbrainz-server`.
- Nạp: `read_csv('mbdump/artist', delim='\t', header=false, nullstr='\N', columns={...})` → bảng DuckDB, khai báo `PRIMARY KEY` và `FOREIGN KEY` (để các công cụ đọc FK từ catalog).
- Schema trong DuckDB:
  - `main`: các bảng MusicBrainz (giữ **tên gốc**, không đổi tên, để giữ độ khó thật).
  - `ext`: dữ liệu Wikidata (`wd_artist`, `wd_label_vi`, `wd_alias_vi`, `artist_alias_vi`).
  - `idx`: chỉ mục phục vụ EL (`entity_name`, embedding), không đưa vào ngữ cảnh Text-to-SQL.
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

Cho phần mở rộng (§9) cần thêm: item **không có** `P434` nhưng có nhãn `vi`; nhãn/bí danh `en` và ngôn ngữ gốc (`zh`, `ja`, `ko`…); thuộc tính `P31`, `P106`, `P21`, `P27`, `P495`/`P740` (xuất xứ nhóm), `P569/P570`, `P571`, `P463/P527`, và `P297` (mã ISO) của quốc gia. **Không** dùng `P434` làm đặc trưng.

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

- **Lớp (Class)**: ánh xạ tới một bảng + điều kiện lọc tùy chọn. Ví dụ `NhomNhac` = `artist` với `artist.type` → `artist_type.name = 'Group'`; `Album` = `release_group` với primary type `Album`. Nhờ vậy *lớp con là ràng buộc*, không phải bảng mới.
- **Thuộc tính dữ liệu (DataProperty)**: ánh xạ tới cột (hoặc biểu thức), kèm kiểu, mô tả tiếng Việt, từ đồng nghĩa, giá trị mẫu/miền giá trị (enum).
- **Quan hệ (ObjectProperty)**: có domain, range, tên tiếng Việt, từ đồng nghĩa, và **đường join chuẩn** = dãy bước join vật lý + điều kiện lọc. Một cặp lớp có thể có nhiều quan hệ (NgheSi–TacPham: `sang_tac`, `viet_loi`), nên quan hệ là **cạnh có tên** trong đa đồ thị.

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
      nam_bat_dau:  { column: artist.begin_date_year, type: int, vi: "Năm sinh (cá nhân) hoặc năm thành lập (nhóm)" }
      gioi_tinh:    { join: [artist.gender = gender.id], column: gender.name, enum: [Male, Female, Other, Not applicable] }
  NhomNhac:
    subclass_of: NgheSi
    filter: "artist.type IN (SELECT id FROM artist_type WHERE name = 'Group')"
    trigger_words: [nhóm nhạc, ban nhạc, band, nhóm]

relations:
  sang_tac:
    domain: NgheSi
    range: TacPham
    vi: "Nghệ sĩ là người sáng tác (soạn nhạc) cho tác phẩm"
    synonyms: [sáng tác, soạn, viết nhạc]
    path:
      - join: l_artist_work ON l_artist_work.entity0 = artist.id
      - join: link          ON link.id = l_artist_work.link
      - join: link_type     ON link_type.id = link.link_type AND link_type.name = 'composer'
      - join: work          ON work.id = l_artist_work.entity1
    physical_joins: 4
  trinh_bay:
    domain: NgheSi
    range: BanThu
    vi: "Nghệ sĩ được ghi danh là người trình bày bản thu"
    path:
      - join: artist_credit_name ON artist_credit_name.artist = artist.id
      - join: recording          ON recording.artist_credit = artist_credit_name.artist_credit
    physical_joins: 2
```

### 3.3 Ontology compiler & validator

`ontology/compiler.py` đọc YAML và sinh ra:

1. **Đồ thị ontology** (`networkx.MultiDiGraph`): nút = lớp, cạnh = quan hệ (kèm cạnh ngược với tên ngược, ví dụ `duoc_sang_tac_boi`). Trọng số cạnh = `physical_joins` (tùy chọn cộng phạt cho quan hệ hiếm dùng).
2. **Đồ thị FK vật lý** (đọc từ catalog DuckDB) — dùng cho phân tích và để chứng minh rằng đường ontology hợp lệ.
3. **Prompt snippets**: văn bản gọn cho từng lớp/quan hệ (xem §5.4).
4. **Tài liệu schema** cho retrieval (C2): một document/bảng, một document/cột, gồm tên, kiểu, mô tả tiếng Việt, giá trị mẫu.
5. **Đặc tả chỉ mục tên** cho EL (từ `name_sources`).

Validator (chạy trong CI/test):
- Mọi bảng/cột được tham chiếu tồn tại trong DB.
- Mỗi `path` biên dịch thành SQL `SELECT COUNT(*) ... LIMIT 1` chạy được và trả về > 0 dòng.
- Mỗi bước join của path tương ứng với một FK thật (hoặc được đánh dấu `virtual: true` có lý do).
- Lớp con có `filter` trả về tập con khác rỗng của lớp cha.

### 3.4 API của `OntologyService`

```python
class OntologyService:
    def classes(self) -> list[ClassDef]: ...
    def relations(self, src: str | None = None, dst: str | None = None) -> list[RelationDef]: ...
    def type_of_mention(self, context_words: list[str]) -> list[str]: ...   # từ kích hoạt → lớp
    def connect(self, concepts: list[str], relations: list[str] = [], k: int = 3) -> list[JoinPlan]: ...
    def render_prompt(self, plan: JoinPlan, detail: Literal["compact", "full"]) -> str: ...
    def schema_items(self, plan: JoinPlan) -> set[tuple[str, str]]: ...      # (bảng, cột) dùng để đánh giá
```

`connect()`:
- 2 khái niệm: k đường ngắn nhất (`nx.shortest_simple_paths`) theo trọng số.
- ≥3 khái niệm: cây Steiner xấp xỉ (`networkx.algorithms.approximation.steiner_tree`) trên đồ thị vô hướng có trọng số; nếu LLM đã chỉ định quan hệ cụ thể thì ép các cạnh đó vào cây trước.
- Trả về `JoinPlan` = danh sách cạnh ontology + đường join vật lý đã nối + tập bảng/cột tối thiểu.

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

1. **Phát hiện mention**: một lời gọi LLM với structured output trả `[{text, coarse_type, span}]`. Danh sách `coarse_type` lấy từ các lớp ontology có `name_sources`. Phương án dự phòng không dùng LLM: so khớp n-gram của câu hỏi với chỉ mục tên (gazetteer), giữ n-gram dài nhất có điểm cao.
2. **Chuẩn hóa**: Unicode NFC → lowercase → gộp gạch nối/nháy (U+2010, U+2011, U+2019 …) → bỏ dấu câu thừa → giữ **hai khóa**: `name_norm` (có dấu) và `name_ascii` (bỏ dấu, `đ→d`). Không dùng `unidecode` thẳng cho tiếng Việt vì cần kiểm soát `đ`.
3. **Sinh ứng viên** từ bảng `idx.entity_name(class, entity_id, name, name_norm, name_ascii, source, locale, is_primary, popularity)`:
   - exact trên `name_norm` và `name_ascii`;
   - BM25 qua DuckDB FTS trên `name_ascii` (bắt đảo trật tự từ, thiếu từ);
   - fuzzy rerank top-200 bằng `rapidfuzz` (`token_sort_ratio`, Jaro-Winkler) — bắt lỗi chính tả;
   - embedding (BGE-M3 hoặc multilingual-e5) của `name + disambiguation + loại + khu vực` — bắt biến thể khác chữ viết/phiên âm. Chỉ precompute cho tập nghệ sĩ có dữ liệu phát hành trong lát cắt; còn lại tính khi cần cho top-50.
4. **Ràng buộc kiểu & ngữ cảnh** (đây là chỗ ontology tham gia):
   - `coarse_type` + từ kích hoạt ("ca sĩ", "nhóm", "hãng đĩa", "album") → tập lớp cho phép; loại ứng viên khác lớp.
   - Từ ngữ cảnh khác trong câu hỏi khớp với thuộc tính/quan hệ ontology: "ca sĩ Việt Nam" → ưu tiên ứng viên có `area` thuộc Việt Nam (qua `area_ancestor`); "bài hát *của* X" → X phải có quan hệ `trinh_bay` (có ít nhất một bản thu).
5. **Xếp hạng**: điểm tổng hợp tuyến tính (tinh chỉnh trên tập dev) hoặc logistic regression trên các đặc trưng: độ tương đồng chuỗi (có dấu/không dấu), cosine embedding, nguồn tên (primary name > alias > wikidata_vi), khớp kiểu, khớp ngữ cảnh, độ phổ biến (log số bản thu/phát hành). **NIL** nếu điểm < ngưỡng; **mơ hồ** nếu khoảng cách top-1 và top-2 < δ → web app hỏi lại người dùng, harness lấy top-1 và ghi cờ `ambiguous`.

### 4.2 Đầu ra cho Text-to-SQL

```text
# Thực thể đã liên kết
- "Sơn Tùng" → NgheSi, artist.id = 123456 (tên trong CSDL: "Sơn Tùng M‐TP", Việt Nam, cá nhân)
- "Châu Kiệt Luân" → NgheSi, artist.id = 78910 (tên trong CSDL: "周杰倫", bí danh: "Jay Chou")
Dùng điều kiện theo id ở trên thay vì so khớp tên.
```

Cấp **id** thay vì tên giải quyết cùng lúc ba vấn đề: biến thể dấu, ký tự đặc biệt, và trùng tên.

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
  alt lỗi thực thi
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

### 5.2 C1 — Toàn bộ schema
DDL đầy đủ ~30 bảng + chú thích FK + mô tả tiếng Việt từng bảng/cột (dạng comment). Là baseline và cũng là "cận trên về độ bao phủ" (recall schema = 100%), nhưng nhiễu cao, prompt dài.

### 5.3 C2 — Schema linking bằng truy xuất (phỏng theo LinkAlign)
Điều chỉnh pipeline truy xuất schema nhiều vòng của LinkAlign cho bối cảnh **một CSDL**:
1. **Viết lại truy vấn**: LLM tách câu hỏi thành các nhu cầu thông tin con (thực thể, thuộc tính, điều kiện), sinh từ khóa tiếng Anh tương ứng.
2. **Truy xuất vòng 1**: tìm top-k bảng và cột trong chỉ mục schema (embedding + BM25, hợp nhất bằng RRF).
3. **Truy xuất bổ sung**: LLM xem tập schema hiện có, chỉ ra thông tin còn thiếu → truy xuất thêm (tối đa 2 vòng).
4. **Lọc**: LLM loại bảng/cột không liên quan.
5. Xuất DDL của tập đã chọn **chỉ kèm các FK giữa chúng** — *không* thêm bảng cầu nối tự động. Đây là điểm khác biệt có chủ đích với C3: retrieval dễ bỏ sót bảng trung gian (`artist_credit_name`, `link`, `link_type`) vì chúng không mang ngữ nghĩa trực tiếp với câu hỏi.

### 5.4 C3 — Dẫn đường join bằng ontology (phỏng theo SchemaGraphSQL)
SchemaGraphSQL cho LLM chọn bảng nguồn/đích rồi tìm đường trên đồ thị FK. Ở đây thay đồ thị FK bằng **đồ thị ontology**:
1. LLM nhận **danh mục khái niệm** gọn (lớp + quan hệ + mô tả tiếng Việt, không có tên bảng) và trả JSON `{concepts: [...], relations: [...], properties: [...]}`.
2. `OntologyService.connect()` tìm đường/cây Steiner, lấy k = 1 (mặc định) hoặc k = 3 đường thay thế nếu có nhiều quan hệ ứng viên.
3. Ngữ cảnh = DDL của các bảng trên đường + mô tả + **gợi ý join tường minh**:

```text
# Đường join gợi ý (ontology)
NgheSi -[sang_tac]-> TacPham -[viet_bang]-> NgonNgu
  artist
  JOIN l_artist_work ON l_artist_work.entity0 = artist.id
  JOIN link ON link.id = l_artist_work.link
  JOIN link_type ON link_type.id = link.link_type AND link_type.name = 'composer'
  JOIN work ON work.id = l_artist_work.entity1
  JOIN work_language ON work_language.work = work.id
  JOIN language ON language.id = work_language.language
```

Biến thể thử thêm: so sánh với SchemaGraphSQL "nguyên bản" (đường ngắn nhất trên **đồ thị FK** thô) để tách đóng góp của *ngữ nghĩa quan hệ* khỏi đóng góp của *tìm đường* nói chung (C3-FK).

### 5.5 C4 — Ontology + liên kết thực thể
- Chạy EL trước; lớp của thực thể đã liên kết được **ép** vào tập khái niệm của C3 (neo nút nguồn), giảm phụ thuộc vào việc LLM đoán khái niệm.
- Ngữ cảnh = ngữ cảnh C3 + khối "Thực thể đã liên kết" (§4.2).
- Ablation cần có để tách hiệu ứng: **C1 + EL** và **C2 + EL** (EL độc lập với ontology đường join), để biết C4 tốt hơn C3 là do EL hay do tương tác.

### 5.6 Công bằng giữa các cấu hình
- Mô tả tiếng Việt của cột/bảng được cấp cho C1–C4 (C2 cũng index chúng). Nếu không, C2 truy xuất tiếng Việt trên tên cột tiếng Anh sẽ thua vì lý do ngoài đề tài. Có thể thêm ablation **C1 không mô tả** để đo riêng giá trị của mô tả.
- Cùng ngân sách: tối đa 1 vòng tự sửa; ghi nhận số lời gọi LLM và token mỗi cấu hình (C2 và C3 tốn thêm lời gọi so với C1 — phải báo cáo trong cột độ trễ/chi phí).
- Cùng few-shot, cùng temperature 0, cùng giới hạn token đầu ra.

### 5.7 Mô hình
- **API**: 1 mô hình mạnh + 1 mô hình rẻ/nhanh (ví dụ một mô hình Claude Sonnet và một mô hình Haiku, hoặc tương đương của nhà cung cấp khác).
- **Mã nguồn mở**: 1 mô hình code cỡ 7–8B và 1 cỡ ~30B (ví dụ họ Qwen-Coder), phục vụ qua vLLM hoặc Ollama với endpoint OpenAI-compatible.
- Chốt phiên bản cụ thể lúc bắt đầu thực nghiệm và ghi vào `configs/models.yaml`; không đổi giữa chừng.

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
  "physical_joins": 5,
  "ontology_hops": 2,
  "ontology_path": ["NgheSi-sang_tac->TacPham", "TacPham-viet_bang->NgonNgu"],
  "gold_tables": ["artist", "l_artist_work", "link", "link_type", "work", "language"],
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
4. Kiểm tra tự động: SQL chạy được, kết quả khác rỗng, có `ORDER BY` nếu có `LIMIT`, kết quả tất định (chạy 2 lần cùng hash), `gold_tables/columns` trích bằng `sqlglot` khớp với khai báo.
5. Hai người gán nhãn độc lập cho ~20% mẫu để đo đồng thuận (nếu có điều kiện).
6. Chia **dev ~30 / test ~120**, phân tầng đều; mọi tinh chỉnh (prompt, ngưỡng EL, k) chỉ dùng dev.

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
| Text-to-SQL | **Execution Accuracy (EX)** | So sánh multiset dòng kết quả (bỏ qua thứ tự nếu gold không `ORDER BY`), cho phép hoán vị cột, chuẩn hóa số (sai số 1e-6) và chuỗi; timeout 30s = sai |
| Schema linking | Table P/R/F1, Column P/R/F1 | Trích bảng/cột từ SQL dự đoán bằng `sqlglot`, so với gold. Thêm **context recall**: ngữ cảnh schema đưa vào prompt có chứa đủ bảng gold không (đo trần của C2/C3) |
| Đường join | Join-edge F1, Exact path match | Trích tập cạnh join `(bảng.cột = bảng.cột)` + điều kiện `link_type.name`; so tập cạnh với gold; exact match = trùng hoàn toàn |
| EL | Mention P/R/F1, Accuracy@1, Recall@k ứng viên, NIL accuracy | Theo `entities` trong gold |
| Hiệu năng | Độ trễ p50/p95 theo từng giai đoạn, số lời gọi LLM, token, chi phí ước tính | Đo trong harness |

### 7.3 Phân tích
- EX theo tầng join × cấu hình × mô hình (biểu đồ cột nhóm).
- **Ma trận lỗi** gán nhãn bán tự động: sai bảng, thiếu bảng cầu nối, sai điều kiện join, sai `link_type`, sai thực thể, sai lọc giá trị, sai gộp nhóm, lỗi cú pháp. Quy tắc tự động từ so sánh tập bảng/cạnh/thực thể; phần còn lại gán tay.
- **Ý nghĩa thống kê**: với ~120 câu test, dùng **McNemar** cho từng cặp cấu hình và khoảng tin cậy bootstrap 95% cho EX; nêu rõ hạn chế cỡ mẫu.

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
| `POST /disambiguate` | Người dùng chọn ứng viên khi EL mơ hồ, chạy lại từ bước sinh SQL |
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
Kết nối DuckDB `read_only=True`; `sqlglot` parse và chỉ chấp nhận một câu `SELECT`/`WITH`; chặn các hàm đọc file (`read_csv`, `read_parquet`, `COPY`, `ATTACH`, `INSTALL/LOAD`); tự thêm `LIMIT 1000`; timeout qua `connection.interrupt()` từ luồng giám sát.

Phương án nếu thiếu thời gian: Streamlit + `streamlit-agraph` cho đồ thị, vẫn gọi cùng pipeline.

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

Item nghệ sĩ: `P31 = Q5` và `P106` thuộc nhóm nghề âm nhạc (ca sĩ, nhạc sĩ, nhạc công…), hoặc `P31` thuộc nhóm nhạc/dàn nhạc/hợp xướng (Q215380 và các lớp con qua `P279*`).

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
- Không dùng quan hệ URL Wikidata trong MusicBrainz (`l_artist_url`); bảng này vốn không nằm trong lát cắt.

**Chia tập và phân tầng**
- Chia L theo QID thành train 60% / dev 20% / test 20%.
- Phân tầng test theo bốn trục, để báo cáo F1 theo từng tầng:
  1. *Độ mơ hồ*: số nghệ sĩ MB có cùng khóa tên chuẩn hóa (1, 2–5, >5).
  2. *Độ nổi tiếng*: số bản thu trong MB (0, ít, nhiều).
  3. *Độ đầy đủ thông tin*: số thuộc tính so sánh được ở cả hai phía (năm, quốc gia, giới tính, thành viên).
  4. *Chữ viết*: tên MB là chữ Latin hay không; nhãn `vi` có trùng tên MB sau chuẩn hóa hay không.
- **Mô phỏng NIL**: với 20% item test, xóa nghệ sĩ đáp án khỏi *M* khi chạy. Hệ thống đúng nếu trả NIL. Nhờ vậy đo được khả năng "biết khi nào không khớp", điều mà nhóm U đòi hỏi.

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
    countries: set[int]              # tập area.id cấp quốc gia
    related_names: set[str]          # thành viên / nhóm đã tham gia, đã chuẩn hóa
    popularity: float                # log(số bản thu) hoặc log(số sitelink)
```

| Thuộc tính | Wikidata | MusicBrainz (qua ontology) |
|---|---|---|
| `kind` | `P31` (Q5 → person, Q215380 → group…) | `artist.type` → `artist_type.name` |
| `gender` | `P21` | `artist.gender` → `gender.name` |
| `begin_year` | `P569` (người), `P571` (nhóm); chỉ lấy khi độ chính xác ≥ năm | `artist.begin_date_year` |
| `countries` | `P27` (người), `P495`/`P740` (nhóm) → quốc gia → `P297` (mã ISO) | `artist.area`, `artist.begin_area` → `area_ancestor` → quốc gia → `iso_3166_1` |
| `related_names` | `P463` (thành viên của), `P527` (gồm có) | `l_artist_artist` với `link_type.name = 'member of band'` |

Hai phía nối quốc gia qua **mã ISO 3166-1** chứ không qua tên, nên tránh được khác biệt ngôn ngữ.

### 9.4 Blocking

Mỗi `w` lấy ứng viên từ hợp của ba bộ sinh khóa, áp lên **mọi** tên của `w` (vi, en, ngôn ngữ gốc, bí danh):

1. **Khóa tên**: `name_ascii`, và `name_ascii` có token sắp xếp (bắt đảo họ/tên).
2. **MinHash LSH** trên 3-gram ký tự: bắt lỗi chính tả, biến thể phiên âm.
3. **ANN embedding** top-k (k = 20) trên tên, bằng mô hình đa ngữ: bắt khác chữ viết.

Khóa quá phổ biến (> 500 bản ghi MB, ví dụ tên một từ rất thông dụng) không sinh cặp, các ứng viên này trông vào ANN.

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
| R1 | `name_exact` và là ứng viên duy nhất có tên trùng trong block → khớp | `name_exact` và **không có mâu thuẫn cứng** (loại, giới tính, năm > 1, quốc gia rời nhau) → khớp; nếu nhiều ứng viên thỏa, chọn ứng viên có nhiều thuộc tính khớp nhất |
| R2 | `name_jw_max ≥ 0,95` và duy nhất → khớp | `name_jw_max ≥ 0,90` và **≥ 2 thuộc tính khớp** → khớp |
| R3 | còn lại → NIL | còn lại → NIL |

Ngưỡng chọn trên dev, cố định trước khi chạy test.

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
│   ├── schema.py         # Pydantic models cho YAML
│   ├── compiler.py       # → đồ thị, prompt, chỉ mục schema
│   ├── service.py        # OntologyService
│   └── validate.py
├── etl/
│   ├── load_musicbrainz.py
│   ├── slice.py
│   ├── build_area_ancestor.py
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
│   ├── api/              # FastAPI
│   └── web/              # React + Cytoscape.js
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
| 5. Web app | Demo | Đi hết luồng hỏi → kết quả với đủ 4 panel |
| 6. ER | P/R/F1 + bí danh mới + đánh giá lại EL | |

Giai đoạn 5 và 6 có thể song song với 4 sau khi 3 xong.

### 11.2 Rủi ro & giảm thiểu

| Rủi ro | Giảm thiểu |
|---|---|
| Ít nghệ sĩ Việt trong MusicBrainz, dữ liệu thưa | Benchmark kết hợp nghệ sĩ quốc tế; khai thác nhóm Hán-Việt/phiên âm; kiểm tra độ phủ trước khi chốt câu hỏi |
| "Bài hát" mơ hồ (recording vs work), "album" (release vs release_group) | Hướng dẫn gán nhãn ghi rõ quy ước; ontology định nghĩa từ đồng nghĩa; ghi nhận trong phân tích lỗi |
| Cỡ benchmark nhỏ → khác biệt không có ý nghĩa thống kê | McNemar + bootstrap CI; báo cáo trung thực; có thể thêm paraphrase để tăng độ bền nhưng tính riêng |
| SPARQL Wikidata timeout | Phân trang theo khoảng QID hoặc theo lô MBID; phương án dự phòng: trích từ JSON dump |
| Chi phí/rate limit API | Cache theo hash prompt; chạy dev trước; dùng mô hình rẻ cho lặp prompt |
| Ontology "tự khớp" benchmark (thiên vị người xây) | Xây ontology **trước** khi viết câu hỏi test; ghi log mọi thay đổi ontology sau đó; nhóm câu viết tay không theo template |
| Mô hình mã nguồn mở không tuân thủ định dạng | Structured output / grammar-constrained decoding (vLLM hỗ trợ), trích SQL bằng regex dự phòng |

---

## 12. Các quyết định cần chốt sớm

1. **Quy mô lát cắt dữ liệu** (đầy đủ hay theo tập nghệ sĩ hạt giống) — ảnh hưởng độ trễ và mức độ trùng tên.
2. **Quy ước "bài hát"** trong benchmark (mặc định đề xuất: recording, trừ khi câu hỏi nói về sáng tác/lời → work).
3. **Mô hình cụ thể** (2 API + 2 mã nguồn mở) và hạ tầng GPU cho mô hình mở.
4. **Mức chi tiết của mô tả tiếng Việt** cấp cho C1/C2 (đề xuất: cấp đầy đủ, cộng ablation C1 không mô tả).
