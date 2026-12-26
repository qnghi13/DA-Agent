import type { ChangeWords, CompareWords, CorrelationWords, DistributionWords, DrillWords, ForecastWords, Messages, Params, TrendWords } from "./en";

const SHAPES: Record<string, string> = {
  symmetric: "đối xứng",
  "right-skewed": "lệch phải",
  "left-skewed": "lệch trái",
};
const STRENGTHS: Record<string, string> = { weak: "yếu", moderate: "vừa", strong: "mạnh" };
type NoteParams = Record<string, unknown>;

function compareWords(p: CompareWords): string {
  const { measure, groups, highest, lowest } = p;
  if (p.medians) {
    const medians = `(trung vị ${p.medians[0]} và ${p.medians[1]})`;
    return groups === 2
      ? `${measure} ở ${highest} thường cao hơn ở ${lowest} ${medians}.`
      : `${measure} khác nhau giữa ${groups} nhóm: thường cao nhất ở ${highest}, thấp nhất ở ${lowest} ${medians}.`;
  }
  return groups === 2
    ? `${measure}: ${highest} trung bình cao hơn ${lowest} ${p.difference}.`
    : `${measure} khác nhau giữa ${groups} nhóm: trung bình cao nhất ở ${highest}, thấp nhất ở ${lowest}, chênh ${p.difference}.`;
}

/** Tiếng Việt. Typed against `en`, so a missing or extra key fails the type check. */
export const vi: Messages = {
  locale: "vi-VN",
  language: {
    label: "Ngôn ngữ",
  },
  common: {
    loading: "Đang tải",
    cancel: "Huỷ",
    close: "Đóng",
    save: "Lưu",
    saving: "Đang lưu…",
    retry: "Thử lại",
    done: "Xong",
  },
  account: {
    menu: "Tài khoản",
    operator: "Quản trị viên",
    workspace: "Không gian làm việc",
    operatorSession: "Phiên quản trị",
    workspaceMember: "Thành viên",
    inviteOperator: "Mời quản trị viên",
    inviteDevice: "Mời người khác hoặc thêm thiết bị",
    signOut: "Đăng xuất",
    inviteText: (operator: boolean) =>
      `Ai mở liên kết này trong vòng 15 phút sẽ đăng nhập vào ${operator ? "trang quản trị" : "không gian làm việc này"}. Liên kết chỉ dùng được một lần.`,
    link: "Liên kết đăng nhập",
    copied: "Đã sao chép",
    copy: "Sao chép liên kết",
    creating: "Đang tạo…",
    create: "Tạo liên kết đăng nhập",
  },
  signIn: {
    title: "Đăng nhập",
    intro:
      "Mở liên kết đăng nhập mà quản trị viên hoặc đồng nghiệp gửi cho bạn. Mỗi liên kết dùng được một lần, trong 15 phút.",
    linkUsed: "Liên kết đăng nhập này đã được dùng hoặc đã hết hạn. Hãy xin một liên kết mới.",
    sessionEnded: "Phiên làm việc đã kết thúc. Hãy đăng nhập lại.",
    keyRefused: "API key này không được chấp nhận.",
    keyLabel: "API key của không gian làm việc",
    checking: "Đang kiểm tra…",
    keyNote: "Trình duyệt này chỉ giữ phiên đăng nhập, không lưu key.",
    withKey: "Đăng nhập bằng API key",
    tagline: "Hỏi về bảng tính của bạn, với câu trả lời truy ngược được tới từng truy vấn.",
    operations: "Vận hành",
  },
  workspace: {
    openDatasets: "Mở danh sách dữ liệu",
    hideDatasets: "Ẩn danh sách dữ liệu",
    showDatasets: "Hiện danh sách dữ liệu",
    newDataset: "Dữ liệu mới",
    datasets: "Dữ liệu",
    noDatasets: "Chưa có dữ liệu nào.",
  },
  theme: {
    label: "Giao diện",
    system: "Theo hệ thống",
    light: "Sáng",
    dark: "Tối",
  },
  setup: {
    stepsLabel: "Các bước thiết lập dữ liệu",
    steps: ["Tải lên", "Duyệt cách đọc", "Sẵn sàng"],
  },
  upload: {
    intro:
      "Tải lên tệp CSV, Excel hoặc SQLite, kèm tài liệu Markdown hoặc văn bản giải thích chúng nếu có. Agent sẽ đề xuất cách đọc dữ liệu; bạn duyệt đề xuất đó trước khi đặt câu hỏi.",
    name: "Tên",
    namePlaceholder: "Doanh số 2026",
    description: "Mô tả",
    optional: "(không bắt buộc)",
    descriptionPlaceholder:
      "Dữ liệu là gì, quy tắc nghiệp vụ, lưu ý. Ví dụ: doanh thu chỉ tính các đơn đã hoàn thành.",
    files: "Tệp",
    dragHere: "Kéo tệp vào đây, hoặc",
    choose: "chọn tệp",
    limits: (files: number, size: string) =>
      `CSV, TSV, Excel, SQLite, Markdown hoặc văn bản · tối đa ${files} tệp, mỗi tệp ${size}`,
    remove: (file: string) => `Bỏ ${file}`,
    unsupported: (files: string) => `Loại tệp không được hỗ trợ: ${files}`,
    tooMany: (max: number) => `Tối đa ${max} tệp.`,
    tooLarge: (files: string) => `Quá lớn: ${files}.`,
    uploading: "Đang tải lên…",
    submit: "Tải lên và tiếp tục",
  },
  spec: {
    title: "Cách đọc dữ liệu được đề xuất",
    intro:
      "Mỗi tệp trở thành một bảng như thế nào. Sửa tên, kiểu, mô tả và cột nhạy cảm ở đây; mọi thứ khác sửa trong JSON.",
    editAs: "Sửa dưới dạng",
    columns: "Các cột",
    notes: "Ghi chú từ đề xuất",
    asJson: "Cách đọc dạng JSON",
    needsTables: "cách đọc cần có danh sách tables",
    invalidJson: (error: string) => `JSON không hợp lệ: ${error}`,
    discardEdits: "Bỏ các thay đổi",
    sending: "Đang gửi…",
    saveAndRebuild: "Lưu và dựng lại",
    approve: "Duyệt",
    from: (source: string) => `từ ${source}`,
    columnCount: (count: number) => `${count} cột`,
    description: "Mô tả",
    sourceColumn: "Cột gốc",
    name: "Tên",
    type: "Kiểu",
    sensitive: "Nhạy cảm",
    sensitiveHint: "Dữ liệu cá nhân: cột này bị bỏ khỏi dữ liệu được dựng",
    nameOf: (column: string) => `Tên của ${column}`,
    typeOf: (column: string) => `Kiểu của ${column}`,
    descriptionOf: (column: string) => `Mô tả của ${column}`,
    isSensitive: (column: string) => `${column} là dữ liệu nhạy cảm`,
    types: {
      text: "văn bản",
      integer: "số nguyên",
      number: "số",
      money: "tiền",
      quantity: "số lượng",
      date: "ngày",
      datetime: "ngày giờ",
      boolean: "có/không",
    },
    ruleOps: {
      blank: "trống",
      not_blank: "không trống",
      equals: "bằng",
      starts_with: "bắt đầu bằng",
      contains: "có chứa",
    },
    fillDown: (columns: string) => `Điền tiếp xuống: ${columns}`,
    dedupe: "Các dòng lặp lại y hệt sẽ bị bỏ.",
    excludeWhere: (conditions: string) => `Bỏ các dòng có ${conditions}`,
  },
  dataset: {
    isReady: (name: string) => `${name} đã sẵn sàng`,
    readyText:
      "Dữ liệu đã được dựng theo cách đọc bạn duyệt. Hãy hỏi bằng lời của bạn; mỗi câu trả lời đều kèm các truy vấn đứng sau nó.",
    ask: "Đặt câu hỏi",
    statusText: {
      uploaded: "Đang đọc tệp và đề xuất cách đọc. Việc này có thể mất một phút.",
      proposed: "Xem cách các tệp sẽ được đọc, rồi duyệt hoặc sửa.",
      building: "Đang dựng lại dữ liệu theo cách đọc bạn đã sửa.",
      ready: "",
      failed: "Không chuẩn bị được dữ liệu. Chi tiết ở bên dưới.",
    },
    noDetails: "Không có thông tin chi tiết.",
    filesAndReport: "Tệp và báo cáo dựng dữ liệu",
    delete: "Xoá dữ liệu",
    confirmDelete: (name: string) =>
      `Xoá ${name}? Các tệp, mọi câu trả lời và cuộc trò chuyện về dữ liệu này, ghi chú và chỉ số sẽ bị xoá vĩnh viễn.`,
  },
  summary: {
    tables: "Bảng",
    size: (rows: string, columns: number) => `${rows} dòng · ${columns} cột`,
    problems: "Vấn đề cần xem",
    proposalProblems: "Vấn đề trong đề xuất",
    droppedRules: "Quy tắc loại dòng đã bỏ",
    deduplicated: "Dòng lặp y hệt đã bỏ",
    files: (count: number) => `Tệp (${count})`,
    storedAs: (name: string) => `lưu thành ${name}`,
    documents: (count: number) => `${count} tài liệu giải thích dữ liệu.`,
    approvedSpec: "Cách đọc đã duyệt",
    filled: (share: string) => `${share} có giá trị`,
    distinct: (count: string) => ` · ${count} giá trị khác nhau`,
    notRead: (count: string, _n: number, type: string, samples: string) =>
      `${count} ô không đọc được thành ${type}${samples ? `, ví dụ ${samples}` : ""}`,
    groups: (text: string) => `Nhóm trạng thái: ${text}`,
    unmapped: (values: string) => `Chưa có nhóm trạng thái: ${values}`,
    blankValue: "(trống)",
    statusLabels: {
      completed: "hoàn thành",
      in_progress: "đang xử lý",
      cancelled: "huỷ",
      returned: "trả hàng",
      other: "khác",
    },
  },
  chart: {
    download: "Tải biểu đồ",
    downloadAs: (format: string) => `Tải dạng ${format}`,
    failed: "Không vẽ được biểu đồ này.",
  },
  versionStatus: {
    review: "Xem lại",
    discard: "Bỏ",
    dismiss: "Đóng",
    versions: "Các phiên bản",
    version: (n: number) => `Phiên bản ${n}`,
    statuses: {
      uploaded: "đã tải lên",
      checking: "đang kiểm tra",
      needs_choice: "cần quyết định",
      proposed: "chờ duyệt",
      building: "đang dựng",
      applied: "đã áp dụng",
      failed: "lỗi",
      discarded: "đã bỏ",
    },
  },
  metricDialog: {
    title: "Lưu một định nghĩa",
    intro: "Các câu hỏi mới dùng tên này sẽ được tính theo cách này, cho mọi người trong không gian làm việc.",
    saved: "Đã lưu. Áp dụng từ câu hỏi tiếp theo của bạn.",
    namePlaceholder: "Doanh thu",
    aliases: "Tên khác (cách nhau bằng dấu phẩy)",
    aliasesPlaceholder: "Doanh số, tiền bán",
    replaces: "Lưu một tên bạn đã dùng sẽ thay định nghĩa cũ của nó.",
    save: "Lưu định nghĩa",
  },
  addFiles: {
    title: "Thêm tệp",
    intro: (name: string) =>
      `Các tệp mới sẽ thành phiên bản tiếp theo của ${name}. Các câu trả lời trước vẫn giữ dữ liệu mà chúng đã dùng.`,
    choose: "Chọn tệp để thêm",
    whatToDo: (file: string) => `Làm gì với ${file}`,
    add: "Thêm",
    replace: (file: string) => `Thay ${file}`,
  },
  versionReview: {
    exact: (rows: string) => `${rows} dòng mới trùng y hệt các dòng cũ.`,
    sameKey: (rows: string, key: string) => `${rows} dòng mới có cùng ${key || "khoá"} với các dòng cũ.`,
    insideDates: (rows: string, column: string | null) =>
      `${rows} dòng mới nằm trong khoảng ngày mà dữ liệu cũ đã có${column ? ` (${column})` : ""}.`,
    nearMatch: (table: string, extra: number, missing: number) =>
      `Trông giống ${table}, nhưng các cột khác nhau: +${extra} −${missing}. Nó sẽ là một bảng riêng.`,
    newColumns: (columns: string) => `Cột mới: ${columns}.`,
    missingColumns: (columns: string) => `Cột bị thiếu: ${columns}.`,
    newTables: "Bảng mới",
    newTablesText: "Các tệp mới trở thành bảng như thế nào. Sửa tên, kiểu và mô tả trước khi thêm.",
    repairs: "Đề xuất sửa các bảng đã có",
    repairsText:
      "Một số giá trị trong các tệp mới không đọc được. Những thay đổi về cách đọc bảng này có thể khắc phục điều đó.",
    parseProblems: "Vấn đề khi đọc dữ liệu",
    noFix: (problem: string) => `Agent không đề xuất được cách sửa: ${problem}`,
    removed: "Các bảng sẽ biến mất",
    notInNewFiles: "không có trong các tệp mới.",
    staleMetrics: (names: string) => `Các định nghĩa đã lưu sẽ ngừng hoạt động: ${names}.`,
    chooseFor: (tables: string) => `Hãy chọn cách xử lý cho: ${tables}.`,
    applyAnyway: "Vẫn áp dụng",
    apply: "Áp dụng",
    overlapTitle: "các dòng mới trùng với dữ liệu cũ",
    empty: "trống",
    overlapChoice: (table: string) => `Xử lý phần trùng trong ${table} thế nào`,
    choices: {
      replace: "Thay tệp cũ",
      drop_overlap: "Bỏ các dòng trùng",
      keep_both: "Giữ cả hai",
    },
    oldFile: "Tệp cũ cần thay",
    chooseFile: "Chọn một tệp",
    acceptChange: "Chấp nhận thay đổi cho",
    before: "trước:",
    after: "sau:",
  },
  evidence: {
    tabs: { steps: "Các bước", sql: "SQL", data: "Dữ liệu", report: "Báo cáo" },
    noSteps: "Không có bước nào được ghi lại cho lần chạy này.",
    checksFound: "Các phép kiểm tra phát hiện gì",
    noQueries: "Agent không chạy truy vấn nào.",
    noResults: "Không có kết quả truy vấn.",
    traceAttempt: (attempt: number) => `Trace, lần thử ${attempt}`,
    openTrace: "Mở trace",
    queryFailed: "Truy vấn thất bại.",
    query: (n: number) => `Truy vấn ${n}`,
    edited: " · đã sửa",
    editQuery: (n: number) => `Sửa truy vấn ${n}`,
    edit: "Sửa",
    copyQuery: (n: number) => `Sao chép truy vấn ${n}`,
    sqlFor: (n: number) => `SQL của truy vấn ${n}`,
    running: "Đang chạy…",
    run: "Chạy",
    reset: "Đặt lại",
    editHint: "Một câu SELECT trên dữ liệu này. Ctrl+Enter để chạy.",
    editedRows: (truncated: boolean, rows: string, _n: number) =>
      `Truy vấn đã sửa · ${truncated ? "đầu tiên " : ""}${rows} dòng`,
    theEditedQuery: "truy vấn đã sửa",
    noRows: "Không có dòng nào.",
    showingFirst: (n: number, truncated: boolean) =>
      `Đang hiện ${n} dòng đầu tiên${truncated ? " của một kết quả dài hơn" : ""}.`,
    queryRows: (index: number, truncated: boolean, rows: string, _n: number) =>
      `Truy vấn ${index} · ${truncated ? "đầu tiên " : ""}${rows} dòng`,
    queryLabel: (n: number) => `truy vấn ${n}`,
    exportFailed: "Xuất tệp thất bại.",
    downloadAs: (label: string) => `Tải ${label} dạng CSV`,
    preparing: "Đang chuẩn bị tệp…",
    downloadCsv: "Tải CSV",
    runLabel: "Lần chạy",
    copyRunId: (id: string) => `Sao chép mã lần chạy ${id}`,
    copyId: "Sao chép mã",
    downloadReport: "Tải báo cáo",
    report: "Báo cáo lần chạy",
  },
  chat: {
    asOf: (date: string) => `Tính đến ${date}`,
    queued: "Đang chờ",
    running: "Đang chạy",
    waiting: "Đang chờ máy xử lý",
    working: "Đang làm…",
    planned: (count: number) => (count ? `Đã lên kế hoạch ${count} bước` : "Đã lên kế hoạch các bước"),
    checked: "Đã đối chiếu câu trả lời với dữ liệu",
    checkFailed: "Phép kiểm tra phát hiện vấn đề, nên agent làm tiếp",
    rows: (rows: string, _n: number) => ` · ${rows} dòng`,
    problem: "Có vấn đề",
    runFailed: (error: string | null) => `Lần chạy thất bại${error ? `: ${error}` : "."}`,
    needsDetail: "Agent cần thêm chi tiết:",
    askAgain: "Hãy hỏi lại và thêm chi tiết đó vào câu hỏi.",
    noAnswer: "Không có câu trả lời.",
    showWork: "Xem cách làm",
    copy: "Sao chép",
    correct: "Sửa",
    correctHint: "Dạy agent quy tắc nó làm sai; các câu hỏi mới sẽ theo quy tắc đó",
    howCalculated: "Cách tính",
    openDefinition: "Mở bộ nhớ để xem định nghĩa này",
    usedDefinition: (name: string) => `Đã dùng định nghĩa ${name} của bạn`,
    calculation: (n: number, total: number) => `Phép tính ${n} trên ${total}`,
    partial: "Một số bước chưa diễn đạt được bằng lời. Mở Xem cách làm, rồi SQL, để xem toàn bộ truy vấn.",
    saveNamed: (measure: string) => `Lưu “${measure}” thành định nghĩa`,
    saveDefinition: "Lưu thành định nghĩa",
  },
  memory: {
    loading: "Đang tải ghi chú",
    definitions: (n: number) => `Định nghĩa (${n})`,
    noDefinitions:
      "Chưa có định nghĩa nào. Dưới một câu trả lời bạn tin tưởng, mở Cách tính và chọn Lưu thành định nghĩa. Các câu hỏi mới dùng tên đó sẽ được tính theo cùng cách.",
    waiting: (n: number) => `Chờ duyệt (${n})`,
    reject: "Từ chối",
    inUse: (n: number) => `Đang dùng (${n})`,
    noNotes:
      "Chưa có ghi chú nào. Khi một câu trả lời dùng sai quy tắc, hãy sửa ở đây và các câu hỏi mới sẽ theo ghi chú đó.",
    history: (n: number) => `Lịch sử (${n})`,
    teach: "Dạy agent",
    teachText:
      "Ghi chú áp dụng cho các câu hỏi mới về dữ liệu này, cho mọi người trong không gian làm việc. Khi mâu thuẫn, ghi chú được ưu tiên hơn tài liệu của dữ liệu.",
    kindLabel: "Loại ghi chú",
    kinds: {
      correction: {
        label: "Sửa quy tắc",
        hint: "Một quy tắc nghiệp vụ agent làm sai, ví dụ doanh thu không tính những gì.",
      },
      alias: { label: "Tên gọi khác", hint: "Một từ mọi người dùng để chỉ một cột hoặc một giá trị." },
      example: { label: "Ví dụ", hint: "Một câu hỏi và câu SQL trả lời đúng câu hỏi đó." },
    },
    definition: "Định nghĩa",
    question: "Câu hỏi",
    questionPlaceholder: "Câu hỏi, ví dụ: Doanh thu tháng 10 năm 2025",
    notePlaceholder: "Doanh thu không tính các đơn đã huỷ.",
    sqlLabel: "Câu SQL trả lời câu hỏi đó",
    linked: "Gắn với câu trả lời bạn đang sửa.",
    saveNote: "Lưu ghi chú",
    confirmDeleteNote: "Xoá ghi chú này? Các câu hỏi mới sẽ không theo nó nữa.",
    confirmDeleteDefinition: "Xoá định nghĩa này? Các câu hỏi mới sẽ không dùng nó nữa.",
    delete: "Xoá",
    rename: "Đổi tên",
    replaced: "Đã được thay",
    rejected: "Đã từ chối",
    also: (names: string) => ` · còn gọi là ${names}`,
    stale:
      "Dữ liệu đã thay đổi và định nghĩa này không còn khớp, nên các câu hỏi mới bỏ qua nó. Hãy lưu lại từ một câu trả lời mới.",
  },
  conversation: {
    memory: "Bộ nhớ",
    reviewFiles: "Xem lại các tệp mới",
    loadingQuestions: "Đang tải câu hỏi",
    loading: "Đang tải…",
    showEarlier: "Hiện các câu hỏi trước",
    dataVersion: (n: number) => `dữ liệu v${n}`,
    about: "Về dữ liệu này",
    data: "Dữ liệu",
    finishFirst: "Hãy hoàn tất hoặc bỏ các tệp mới trước",
    startOver: "Bắt đầu lại: các câu hỏi mới sẽ không dựa vào các câu ở trên",
    newConversation: "Cuộc trò chuyện mới",
    freshBreak: "Cuộc trò chuyện mới · không nhớ các câu hỏi trước",
    runPanel: "Agent đã đi đến câu trả lời này như thế nào",
    memoryPanel: "Các ghi chú agent làm theo cho dữ liệu này",
    versionPanel: "Các lựa chọn cho tệp bạn đã thêm",
    divider: (files: string, version: number) =>
      `${files ? `Đã thêm ${files}. ` : ""}Các câu trả lời bên dưới dùng dữ liệu phiên bản ${version}.`,
    details: "Chi tiết",
    askAnything: (name: string) => `Hỏi bất cứ điều gì về ${name}`,
    askIntro: "Hãy hỏi bằng lời của bạn. Mỗi câu trả lời đều kèm các truy vấn đứng sau nó, đã được đối chiếu với dữ liệu.",
    yourQuestion: "Câu hỏi của bạn",
    placeholder: "Đặt một câu hỏi về dữ liệu này…",
    asOf: "Tính đến",
    stopping: "Đang dừng…",
    stop: "Dừng",
    stopHint: "Dừng câu hỏi này",
    ask: "Hỏi",
    sendHint: "Gửi (Enter) · Shift+Enter để xuống dòng",
  },
  explain: {
    date: (day: number, month: number, year: number) => `${day}/${month}/${year}`,
    units: {
      day: "ngày",
      month: "tháng",
      year: "năm",
      quarter: "quý",
      hour: "giờ trong ngày",
      weekday: "thứ trong tuần",
      month_of_year: "tháng trong năm",
    },
    rows: "các dòng",
    allColumns: "tất cả các cột",
    count: (of: string | null, distinct: boolean) =>
      of ? `số ${of}${distinct ? " khác nhau" : ""}` : "số dòng",
    aggregate: (func: string, of: string, distinct: boolean) => {
      const subject = distinct ? `các ${of} khác nhau` : of;
      switch (func) {
        case "sum":
          return `tổng ${subject}`;
        case "avg":
          return `trung bình ${subject}`;
        case "min":
          return `${subject} nhỏ nhất`;
        case "max":
          return `${subject} lớn nhất`;
        case "median":
          return `trung vị ${subject}`;
        default:
          return `${func} ${subject}`;
      }
    },
    where: (text: string, conditions: string) => `${text} khi ${conditions}`,
    and: " và ",
    or: " hoặc ",
    matches: {
      ignore_case: " (không phân biệt hoa thường)",
      ignore_accents: " (không phân biệt dấu)",
      ignore_case_and_accents: " (không phân biệt hoa thường và dấu)",
    },
    comparisons: {
      equals: "là",
      not_equals: "khác",
      greater: "lớn hơn",
      at_least: "ít nhất là",
      less: "nhỏ hơn",
      at_most: "nhiều nhất là",
      starts_with: "bắt đầu bằng",
      ends_with: "kết thúc bằng",
      contains: "có chứa",
    },
    period: (subject: string, from: string, to: string) => `${subject} từ ${from} đến ${to}`,
    onOrAfter: (subject: string, from: string) => `${subject} từ ${from} trở đi`,
    onOrBefore: (subject: string, to: string) => `${subject} đến hết ${to}`,
    is: (subject: string, values: string) => `${subject} là ${values}`,
    isNot: (subject: string, values: string) => `${subject} không phải ${values}`,
    between: (subject: string, low: string, high: string) => `${subject} từ ${low} đến ${high}`,
    empty: (subject: string) => `${subject} trống`,
    notEmpty: (subject: string) => `${subject} không trống`,
    isYes: (subject: string) => `${subject} là có`,
    isNo: (subject: string) => `${subject} là không`,
    matchedWith: (table: string, on: string) => `ghép với ${table}${on ? ` theo ${on}` : ""}`,
    keptUnmatched: " (giữ cả dòng không ghép được)",
    top: (descending: boolean, limit: number, by: string) =>
      `${limit} dòng ${descending ? "cao" : "thấp"} nhất theo ${by}`,
    sorted: (by: string, descending: boolean) =>
      `sắp xếp theo ${by}, ${descending ? "cao" : "thấp"} nhất trước`,
    firstRows: (limit: number) => `${limit} dòng đầu tiên`,
    eachCombinationOnce: (columns: string) => `${columns}, mỗi tổ hợp một lần`,
    labels: {
      data: "Dữ liệu",
      calculated: "Phép tính",
      shows: "Hiển thị",
      rowsWhere: "Chỉ lấy dòng có",
      groupedBy: "Nhóm theo",
      groupsWhere: "Chỉ lấy nhóm có",
      shown: "Cách hiển thị",
    },
  },
  metrics: {
    onlyRowsWhere: (measure: string, filters: string) => `${measure}, chỉ tính dòng có ${filters}`,
    nameMissing: "Hãy đặt tên cho định nghĩa.",
    nameTooLong: (max: number) => `Tên dài tối đa ${max} ký tự.`,
    tooManyAliases: (max: number) => `Tối đa ${max} tên khác.`,
    aliasTooLong: (max: number) => `Mỗi tên khác dài tối đa ${max} ký tự.`,
  },
  run: {
    planning: "Đang lên kế hoạch",
    checking: "Đang kiểm tra câu trả lời",
    querying: (count: number) => `Đang truy vấn dữ liệu · ${count} truy vấn`,
    reading: "Đang đọc dữ liệu",
    queries: (count: number) => `${count} truy vấn`,
    stopped: "Đã dừng",
    failed: "Thất bại",
    verified: "Đã kiểm chứng",
    needsDetail: "Cần thêm chi tiết",
    noAnswer: "Không có câu trả lời",
    yes: "Có",
    no: "Không",
    tools: {
      describe_dataset: "Đọc mô tả các bảng",
      run_sql: "Truy vấn dữ liệu",
      make_chart: "Vẽ biểu đồ",
      search_rules: "Tra quy tắc nghiệp vụ",
      submit_answer: "Đưa ra câu trả lời",
      analyze: "Chạy một phân tích",
    },
    stopReasons: {
      answered: "Đã trả lời",
      needs_clarification: "Agent cần thêm chi tiết để trả lời.",
      iteration_limit: "Đã dừng sau quá nhiều bước mà chưa có câu trả lời.",
      budget_exceeded: "Đã dừng: câu hỏi này chạm mức chi phí tối đa.",
      llm_error: "Không kết nối được tới mô hình ngôn ngữ.",
      invalid_tool_call: "Mô hình liên tục gọi công cụ sai cách.",
      no_tool_call: "Mô hình dừng mà không trả lời.",
      cancelled: "Bạn đã dừng câu hỏi này.",
      deadline_exceeded: "Đã dừng: câu hỏi này hết thời gian.",
    },
  },
  feedback: {
    thanks: "Cảm ơn bạn",
    sayWhy: "Nói lý do",
    good: "Câu trả lời tốt",
    goodHint: "Câu trả lời tốt: giữ lại làm phép kiểm tra cho các phiên bản sau",
    bad: "Câu trả lời chưa tốt",
    takeBack: "Rút lại",
    whatWrong: "Sai ở đâu? (không bắt buộc)",
    reasonsLabel: "Lý do",
    note: "Ghi chú",
    notePlaceholder: "Còn gì khác không? Ví dụ: con số đúng là bao nhiêu.",
    skip: "Bỏ qua",
    send: "Gửi",
    reasons: {
      wrong_number: "Sai số liệu",
      misunderstood: "Trả lời một câu hỏi khác",
      should_abstain: "Lẽ ra nên nói là không xác định được",
      unclear: "Khó hiểu",
      other: "Lý do khác",
    },
  },
  status: {
    uploaded: "Đang đọc",
    proposed: "Chờ duyệt",
    building: "Đang dựng",
    ready: "Sẵn sàng",
    failed: "Lỗi",
  },
  profile: {
    mean: (value: string) => ` · trung bình ${value}`,
    noRepeats: (examples: string) => `không giá trị nào lặp lại, ví dụ ${examples}`,
  },
  insights: {
    title: "Điểm đáng chú ý",
    ask: "Hỏi về điều này",
    changeQuestion: (label: string, month: string) => `Vì sao ${label} thay đổi trong ${month}?`,
    trendQuestion: (label: string) => `${label} thay đổi thế nào qua từng tháng?`,
    dayQuestion: (day: string) => `Ngày ${day} có gì khác thường?`,
    changeDetail: (dimension: string, segment: string, share: number | null) =>
      `Chủ yếu ở ${dimension} ${segment}${share === null ? "" : ` (${share}% mức thay đổi)`}.`,
    daysDetail: (days: string) => `Vào ${days}.`,
  },
  deep: {
    toggle: "Phân tích sâu",
    toggleHint:
      "Chia câu hỏi thành vài phần, trả lời từng phần rồi viết một báo cáo ngắn. Lâu hơn và tốn bằng vài câu hỏi.",
    planning: "Đang lập kế hoạch phân tích…",
    reporting: "Đang viết báo cáo…",
    part: (n: number) => `Phần ${n}`,
    showPart: "Xem phần này",
    hidePart: "Ẩn phần này",
    skipped: "Chưa chạy: đã hết ngân sách hoặc thời gian trước phần này.",
    notAnswered: "Phần này không trả lời được.",
    fallback:
      "Không kiểm tra được bản tóm tắt với dữ liệu, nên dưới đây là câu trả lời của từng phần như đã tìm được.",
  },
  suggestions: {
    generic: [
      "Tổng theo từng tháng là bao nhiêu?",
      "Mục nào xuất hiện nhiều nhất?",
      "Dữ liệu trải từ ngày nào đến ngày nào?",
    ],
    totalByMonth: (amount: string) => `Tổng ${amount} theo từng tháng là bao nhiêu?`,
    total: (amount: string) => `Tổng ${amount} là bao nhiêu?`,
    top5: (category: string, amount: string) => `5 ${category} nào có tổng ${amount} cao nhất?`,
    countByStatus: (status: string) => `Mỗi ${status} có bao nhiêu dòng?`,
    bestMonth: (amount: string) => `Tháng nào có tổng ${amount} cao nhất?`,
    dateRange: (date: string) => `${date} trải từ ngày nào đến ngày nào?`,
  },
  versions: {
    stuck: "Việc kiểm tra các tệp mới đã dừng giữa chừng. Hãy bỏ chúng và thêm lại.",
    checking: "Đang kiểm tra các tệp mới…",
    needsDecision: "Các tệp mới của bạn cần một quyết định",
    adding: "Đang thêm các tệp mới…",
    failed: (error: string | null) => `Không thêm được tệp: ${error ?? "không có thông tin chi tiết"}`,
    discarded: "Đã bỏ các tệp mới",
    tables: (count: number) => `${count} bảng`,
    added: (rows: string, table: string, rate: string | null) =>
      `Đã thêm ${rows} dòng vào ${table}${rate === null ? "" : ` (tỷ lệ đọc được ${rate}%)`}`,
    earlierNewFiles: (files: string) =>
      `Một số dòng này cũng có trong ${files}, được gửi cùng lần tải lên này.`,
  },
  errors: {
    signedOut: "Bạn đã đăng xuất.",
    slowDown: (text: string) => `Chậm lại một chút: ${text}`,
    codes: {
      not_found: (_: Params) => "Không tìm thấy.",
      "upload.too_large": (p: Params) => `Tệp ${p.file} quá lớn.`,
      "upload.too_many_files": (p: Params) => `Tối đa ${p.max} tệp.`,
      "upload.unsupported_type": (p: Params) =>
        `DA-Agent không đọc được loại tệp của ${p.file}. Hãy dùng một trong các loại: ${p.allowed}.`,
      "dataset.not_ready": (_: Params) => "Dữ liệu chưa sẵn sàng.",
      "dataset.changed": (_: Params) => "Dữ liệu đã thay đổi sau câu trả lời này. Hãy hỏi lại.",
      "export.expired": (_: Params) => "Tệp xuất đã hết hạn. Hãy tải lại.",
      "version.already_open": (_: Params) =>
        "Các tệp thêm trước đó vẫn đang được kiểm tra hoặc chờ duyệt. Hãy hoàn tất hoặc bỏ chúng trước.",
      "version.limit": (p: Params) => `Dữ liệu này đã có ${p.max} phiên bản, mức tối đa cho phép.`,
      "limit.sign_in": (_: Params) => "Đăng nhập sai quá nhiều lần từ địa chỉ này.",
      "limit.requests": (_: Params) => "Quá nhiều yêu cầu.",
      "limit.jobs": (_: Params) => "Quá nhiều tác vụ mới trong không gian làm việc này.",
      "limit.budget": (p: Params) => `Không gian làm việc đã dùng hết ngân sách model hôm nay ($${p.limit}).`,
    },
  },
  analysis: {
    whyChanged: "Vì sao thay đổi?",
    whyQuestion: (measure: string, from: string, to: string) =>
      `Vì sao ${measure} thay đổi từ ${from} sang ${to}?`,
    drill: (segment: string, dimension: string) => `Xem ${segment} theo ${dimension}`,
    drillQuestion: (p: DrillWords) =>
      `Từ ${p.before} sang ${p.after}, ${p.measure} của ${p.dimension} ${p.segment} thay đổi ở ${p.next} nào?`,
    whereChanged: "Phần thay đổi tập trung ở",
    otherColumns: "Theo các cột khác",
    notCause: "Đây là chỗ thay đổi, không phải lý do. Dữ liệu không cho biết lý do.",
    flat: "Tổng gần như không đổi; các nhóm bù trừ nhau.",
    method: "Cách tính",
    methods: {
      explain_change:
        "Cộng chỉ số trong từng kỳ rồi tách theo từng giá trị của mỗi cột; các phần cộng lại đúng bằng mức thay đổi.",
      trend: "Một đường thẳng đi qua từng kỳ trọn vẹn; chỉ nói tăng hay giảm khi khó là do ngẫu nhiên.",
      forecast: "Làm trơn hàm mũ trên các kỳ trọn vẹn, kèm khoảng 95%.",
      correlation: "Tương quan Pearson và Spearman trên mọi dòng.",
      outliers: "Điểm số tính từ trung vị; giá trị cách xa trung vị là bất thường.",
      balance:
        "Cộng các phát sinh có dấu đến hết ngày cho từng mục; chỉ mục còn trên 0 mới được tính, nên mục trả thừa không bù cho mục khác.",
      compare_groups:
        "So sánh trung bình các nhóm bằng phép thử không giả định độ phân tán bằng nhau (Welch), trừ khi câu hỏi nêu phép khác.",
      distribution:
        "Độ lệch và độ nhọn trên mọi giá trị, kèm kiểm định phân phối chuẩn (Shapiro-Wilk, trừ khi câu hỏi nêu phép khác).",
    },
    other: "Khác",
    blank: "(trống)",
    status: { new: "mới", gone: "không còn" },
    share: (value: string) => `${value}% mức thay đổi`,
    range: (start: string, end: string) => `${start} đến ${end}`,
    grains: { day: "ngày", week: "tuần", month: "tháng", quarter: "quý", year: "năm" },
    changeHeadline: (p: ChangeWords) =>
      p.direction === "flat"
        ? `${p.measure}, ${p.after}: ${p.total}, gần như bằng ${p.before}.`
        : `${p.measure}, ${p.after}: ${p.total}, ${p.direction === "down" ? "giảm" : "tăng"} ${p.amount}${p.percent ? ` (${p.percent})` : ""} so với ${p.before}.`,
    trendHeadline: (p: TrendWords) =>
      p.direction === "increasing"
        ? `${p.measure} đang tăng, khoảng ${p.slope} mỗi ${p.grain}.`
        : p.direction === "decreasing"
          ? `${p.measure} đang giảm, khoảng ${p.slope} mỗi ${p.grain}.`
          : `${p.measure} không có xu hướng rõ ràng.`,
    forecastHeadline: (p: ForecastWords) => `${p.measure} trong ${p.horizon} ${p.grain} tới, kèm khoảng 95%.`,
    correlationHeadline: (p: CorrelationWords) =>
      p.strength === "none"
        ? `${p.x} và ${p.y} không đi cùng nhau (r = ${p.r}).`
        : `${p.x} và ${p.y}: tương quan ${p.positive ? "thuận" : "nghịch"}, mức ${STRENGTHS[p.strength] ?? p.strength} (r = ${p.r}).`,
    outliersHeadline: (p: { count: string; measure: string }) => `${p.count} giá trị ${p.measure} bất thường.`,
    balanceHeadline: (p: { total: string; items: string; day: string }) =>
      `Còn ${p.total} ở ${p.items} mục, tính đến hết ngày ${p.day}.`,
    compareHeadline: (p: CompareWords) =>
      !p.significant
        ? `Dữ liệu chưa cho thấy khác biệt thật về ${p.measure} giữa ${p.groups} nhóm (${p.p}).`
        : `${compareWords(p)} Khó có khả năng là ngẫu nhiên (${p.p}).`,
    distributionHeadline: (p: DistributionWords) =>
      p.normal
        ? `${p.measure} ${SHAPES[p.shape] ?? p.shape}, và dữ liệu không bác bỏ phân phối chuẩn (${p.rows} giá trị).`
        : `${p.measure} ${SHAPES[p.shape] ?? p.shape} và không theo phân phối chuẩn (${p.rows} giá trị).`,
    notes: {
      unfinished_first: (p: NoteParams) => `Bỏ ${p.period}: dữ liệu bắt đầu từ ${p.data_start}.`,
      unfinished_last: (p: NoteParams) => `Bỏ ${p.period}: dữ liệu chỉ đến ${p.data_end}.`,
      missing_periods: (p: NoteParams) => `${p.count} kỳ ở giữa không có dòng nào.`,
      missing_values: (p: NoteParams) => `${p.count} giá trị ${p.column} bị thiếu và được tính là không có.`,
      interpolated: (_: NoteParams) => "Các kỳ thiếu được nối bằng đường thẳng giữa hai kỳ bên cạnh.",
      rows_without_value: (p: NoteParams) => `${p.count} dòng thiếu giá trị.`,
      coverage_unknown: (p: NoteParams) => `Không rõ khoảng ngày của dữ liệu, nên dùng ${p.start} đến ${p.end}.`,
      flat_total: (_: NoteParams) => "Tổng gần như không đổi, nên không hiện tỷ lệ đóng góp.",
      before_zero: (_: NoteParams) => "Tổng kỳ trước bằng 0, nên không có phần trăm thay đổi.",
      missing_dates: (p: NoteParams) => `${p.count} dòng không có ${p.column}; đã bỏ qua.`,
      later_left_out: (p: NoteParams) => `Bỏ ${p.rows} phát sinh sau ngày ${p.as_of}.`,
      missing_left_out: (p: NoteParams) => `Bỏ ${p.rows} dòng không có ngày hoặc không có số tiền.`,
      no_item: (p: NoteParams) => `Bỏ ${p.rows} dòng không ghi mục nào.`,
      negative_items: (p: NoteParams) => `${p.items} mục đang dưới 0 (tổng ${p.total}) không được tính.`,
      no_group: (p: NoteParams) => `${p.items} mục còn dư không thuộc nhóm nào; ${p.total} của chúng vẫn tính vào tổng.`,
      group_changed: (p: NoteParams) => `${p.items} mục nằm ở hơn một nhóm; mỗi mục tính vào nhóm gần nhất.`,
      no_opened: (p: NoteParams) => `${p.items} mục còn dư không có ngày bắt đầu, nên không thuộc nhóm tuổi nào.`,
      default_disagrees: (p: NoteParams) =>
        `Phép thử được yêu cầu (${p.test}) và phép mặc định (${p.default_test}) cho kết luận khác nhau: ${p.p_value} so với ${p.default_p_value}. Hãy thận trọng với kết quả này.`,
      welch_undefined: (_: NoteParams) => "Có một nhóm không hề biến thiên, nên dùng ANOVA Brown-Forsythe, vốn cũng cho phép độ phân tán khác nhau.",
      means_differ: (p: NoteParams) =>
        `${p.highest} có trung bình cao nhất, nhưng phép thử này so sánh thứ hạng: vài giá trị rất lớn có thể kéo trung bình lên.`,
      small_groups: (p: NoteParams) => `${p.count} nhóm có dưới 30 dòng, nên p-value kém tin cậy hơn.`,
      large_sample: (p: NoteParams) =>
        `Với ${p.rows} giá trị, p-value chỉ là gần đúng; hãy xem cả hình dạng phân phối.`,
      ks_estimated: (_: NoteParams) =>
        "Trung bình và độ lệch lấy từ chính dữ liệu này, nên p-value bị cao hơn thực tế.",
      missing_groups: (p: NoteParams) => `${p.count} dòng không có ${p.column}; đã bỏ qua.`,
      single_row_groups: (p: NoteParams) => `Bỏ ${p.count} nhóm chỉ có một dòng.`,
    },
  },
};
